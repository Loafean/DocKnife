package app.breadknife

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun RulesScreen(model: MainViewModel) {
    val state = model.state
    var typed by rememberSaveable { mutableStateOf("") }
    var open by rememberSaveable { mutableStateOf<String?>(null) }

    LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = 96.dp)) {
        item {
            ListItem(
                headlineContent = { Text("Redact when exporting", fontWeight = FontWeight.Bold) },
                supportingContent = {
                    Text(
                        if (!state.redact) "Off: exports keep all text."
                        else if (state.places > 0) "${countText(state.places, "place")} to remove on ${countText(state.placesPages, "page")}" +
                            if (state.complete) "." else " so far…"
                        else if (state.complete) "Matching text is deleted from the file, not covered up."
                        else "Searching the pages…",
                    )
                },
                trailingContent = { Switch(checked = state.redact, onCheckedChange = model::setRedact) },
            )
        }
        item {
            Column(Modifier.padding(horizontal = 16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = typed,
                        onValueChange = { typed = it },
                        label = { Text("Text to remove") },
                        placeholder = { Text("A name or number") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, imeAction = ImeAction.Done),
                        keyboardActions = KeyboardActions(onDone = {
                            if (typed.isNotBlank()) model.addRule(typed)
                            typed = ""
                        }),
                        modifier = Modifier.weight(1f),
                    )
                    IconButton(
                        onClick = {
                            model.addRule(typed)
                            typed = ""
                        },
                        enabled = typed.isNotBlank(),
                    ) { Icon(Icons.Default.Add, "Add") }
                }
                Text("Ready-made patterns", Modifier.padding(top = 12.dp), style = MaterialTheme.typography.labelLarge)
                for ((group, names) in model.info.presets) {
                    // Patterns for one country stay folded away unless the phone is set to that country.
                    val general = group == "Any country"
                    var shown by rememberSaveable(group) { mutableStateOf(general || group == localCountryName()) }
                    if (!general) {
                        TextButton(onClick = { shown = !shown }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) {
                            Text(group)
                            Icon(if (shown) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
                        }
                    }
                    if (shown) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (name in names) {
                                AssistChip(onClick = { model.addPreset(name) }, label = { Text(name) }, leadingIcon = {
                                    Icon(Icons.Default.Add, null)
                                })
                            }
                        }
                    }
                }
            }
        }
        if (state.ruleProblem.isNotEmpty()) {
            item { Notice(state.ruleProblem, error = true) }
        }
        if (state.rules.isNotEmpty()) {
            item { HorizontalDivider(Modifier.padding(top = 12.dp)) }
        }
        items(state.rules, key = { it.id }) { rule ->
            RuleItem(model, rule, state.complete, expanded = open == rule.id, onExpand = { open = if (open == rule.id) null else rule.id })
        }
        item {
            HorizontalDivider()
            ListItem(
                headlineContent = { Text("Turn redacted pages into images") },
                supportingContent = {
                    Text("Most cautious: only a picture of each redacted page is left. Its text can't be selected or searched any more.")
                },
                trailingContent = { Switch(checked = state.flatten, onCheckedChange = model::setFlatten) },
            )
        }
        if (state.warning.isNotEmpty()) {
            item {
                Notice(state.warning, error = false) {
                    if (state.offerOcr) {
                        FilledTonalButton(onClick = model::runOcr, modifier = Modifier.padding(top = 8.dp)) {
                            Text("Read scanned pages (OCR)")
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun RuleItem(model: MainViewModel, rule: RuleRow, complete: Boolean, expanded: Boolean, onExpand: () -> Unit) {
    Column {
        ListItem(
            modifier = Modifier.clickable(onClick = onExpand),
            leadingContent = { Checkbox(checked = rule.enabled, onCheckedChange = { model.setRule(rule.id, "enabled", it) }) },
            headlineContent = { Text(rule.title, maxLines = 2) },
            supportingContent = {
                if (rule.enabled) Text(if (rule.found == 0 && complete) "Not found" else "Found ${rule.found}${if (complete) "" else "…"}")
                else Text("Off")
            },
            trailingContent = {
                Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, if (expanded) "Hide options" else "Options")
            },
        )
        if (expanded) {
            Column(Modifier.padding(start = 56.dp, end = 16.dp, bottom = 8.dp)) {
                for ((name, label) in model.info.options) {
                    Row(
                        Modifier.fillMaxWidth().clickable(enabled = !(name == "ignore_spacing" && rule.options["regex"] == true)) {
                            model.setRule(rule.id, name, !(rule.options[name] ?: false))
                        },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                        Switch(
                            checked = rule.options[name] ?: false,
                            enabled = !(name == "ignore_spacing" && rule.options["regex"] == true),
                            onCheckedChange = { model.setRule(rule.id, name, it) },
                        )
                    }
                }
                Row {
                    if (!rule.preset) {
                        TextButton(onClick = { model.dialog = Dialog.RuleText(rule) }) {
                            Icon(Icons.Default.Edit, null)
                            Text("Edit text", Modifier.padding(start = 6.dp))
                        }
                    }
                    TextButton(onClick = { model.removeRule(rule.id) }) { Text("Remove rule") }
                }
            }
        }
    }
}

@Composable
private fun Notice(text: String, error: Boolean, extra: @Composable () -> Unit = {}) {
    Card(
        colors = CardDefaults.cardColors(
            containerColor = if (error) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.tertiaryContainer,
        ),
        modifier = Modifier.fillMaxWidth().padding(16.dp),
    ) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.Top) {
                Icon(Icons.Default.Warning, null, Modifier.padding(end = 12.dp))
                Text(text, style = MaterialTheme.typography.bodyMedium)
            }
            extra()
        }
    }
}

/** The phone's country in English ("Netherlands"), to unfold that country's patterns. */
private fun localCountryName(): String = java.util.Locale.getDefault().getDisplayCountry(java.util.Locale.ENGLISH)
