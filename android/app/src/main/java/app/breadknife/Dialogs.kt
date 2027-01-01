package app.breadknife

import android.content.Intent
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import java.util.Locale

private const val MM = 72f / 25.4f

@Composable
fun Dialogs(model: MainViewModel, dialog: Dialog) {
    val close = { model.dialog = null }
    val context = LocalContext.current
    when (dialog) {
        is Dialog.Message -> AlertDialog(
            onDismissRequest = close,
            title = { Text(dialog.title) },
            text = { Text(dialog.text, Modifier.verticalScroll(rememberScrollState())) },
            confirmButton = { TextButton(onClick = close) { Text("OK") } },
        )

        is Dialog.Password -> {
            var password by remember { mutableStateOf("") }
            AlertDialog(
                onDismissRequest = { dialog.answer.complete(null) },
                title = { Text(dialog.file) },
                text = {
                    Column {
                        Text(if (dialog.wrong) "That password is not right. Try again:" else "This file needs a password:")
                        OutlinedTextField(
                            value = password,
                            onValueChange = { password = it },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            modifier = Modifier.padding(top = 8.dp),
                        )
                    }
                },
                confirmButton = { TextButton(onClick = { dialog.answer.complete(password) }) { Text("Open") } },
                dismissButton = { TextButton(onClick = { dialog.answer.complete(null) }) { Text("Skip this file") } },
            )
        }

        is Dialog.Confirm -> AlertDialog(
            onDismissRequest = { dialog.answer.complete(false) },
            title = { Text(dialog.title) },
            text = { Text(dialog.text) },
            confirmButton = {
                Row {
                    if (dialog.other != null) {
                        TextButton(onClick = { dialog.otherAnswer?.complete(true) }) { Text(dialog.other) }
                    }
                    TextButton(onClick = { dialog.answer.complete(true) }) { Text(dialog.yes) }
                }
            },
            dismissButton = { TextButton(onClick = { dialog.answer.complete(false) }) { Text("Cancel") } },
        )

        is Dialog.Crop -> CropDialog(model, dialog, close)

        is Dialog.RuleText -> {
            var text by remember { mutableStateOf(dialog.rule.text) }
            AlertDialog(
                onDismissRequest = close,
                title = { Text("Text to remove") },
                text = { OutlinedTextField(value = text, onValueChange = { text = it }, singleLine = false) },
                confirmButton = {
                    TextButton(onClick = { model.setRuleText(dialog.rule.id, text) }, enabled = text.isNotBlank()) { Text("Save") }
                },
                dismissButton = { TextButton(onClick = close) { Text("Cancel") } },
            )
        }

        is Dialog.Group -> GroupDialog(model, dialog.group, close)

        is Dialog.Exported -> {
            AlertDialog(
                onDismissRequest = close,
                title = { Text("Exported") },
                text = {
                    Column(Modifier.verticalScroll(rememberScrollState())) {
                        Text(dialog.title)
                        if (dialog.summary.isNotEmpty()) Text(dialog.summary, Modifier.padding(top = 12.dp))
                    }
                },
                confirmButton = {
                    Row {
                        dialog.uri?.let { uri ->
                            TextButton(onClick = {
                                val share = Intent(Intent.ACTION_SEND).setType("application/pdf")
                                    .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                runCatching { context.startActivity(Intent.createChooser(share, dialog.name)) }
                            }) { Text("Share") }
                            TextButton(onClick = {
                                val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/pdf")
                                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                runCatching { context.startActivity(view) }
                            }) { Text("Open") }
                        }
                        TextButton(onClick = close) { Text("Close") }
                    }
                },
            )
        }

        Dialog.About -> AlertDialog(
            onDismissRequest = close,
            title = { Text("DocKnife ${model.appVersion}") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text(
                        "Redact and arrange PDFs.\n\n" +
                            "Free software under the GNU AGPL 3.0. Built on PyMuPDF, PDFium, pikepdf and Python.\n\n" +
                            "Documents never leave this phone. The only time the app goes online is to ask GitHub " +
                            "whether there is a new version. Your rules are stored, unencrypted, in the app's " +
                            "private storage and are left out of backups.",
                    )
                    Row(Modifier.fillMaxWidth().padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("Check for updates automatically", Modifier.weight(1f))
                        Switch(checked = model.autoUpdate, onCheckedChange = model::changeAutoUpdate)
                    }
                }
            },
            confirmButton = { TextButton(onClick = close) { Text("OK") } },
            dismissButton = {
                TextButton(onClick = { model.dialog = null; model.checkForUpdate() }) { Text("Check now") }
            },
        )

        is Dialog.Update -> AlertDialog(
            onDismissRequest = close,
            title = { Text("DocKnife ${dialog.release.version} is available") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text("You have ${model.appVersion}. The update keeps your rules.")
                    if (dialog.release.notes.isNotEmpty()) Text(dialog.release.notes, Modifier.padding(top = 12.dp))
                }
            },
            confirmButton = {
                TextButton(onClick = { model.dialog = null; model.installUpdate(dialog.release) }) { Text("Update") }
            },
            dismissButton = { TextButton(onClick = close) { Text("Later") } },
        )

        Dialog.InstallPermission -> AlertDialog(
            onDismissRequest = close,
            title = { Text("Allow updates") },
            text = {
                Text(
                    "Android asks once whether DocKnife may install apps. Turn on \"Allow from this source\", " +
                        "come back, and tap Update again. Android only accepts an update signed by the same " +
                        "developer as the app you have.",
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    close()
                    runCatching { context.startActivity(Updater.installPermissionScreen(context)) }
                }) { Text("Open settings") }
            },
            dismissButton = { TextButton(onClick = close) { Text("Cancel") } },
        )
    }
}

@Composable
private fun CropDialog(model: MainViewModel, dialog: Dialog.Crop, close: () -> Unit) {
    val names = listOf("Left", "Top", "Right", "Bottom")
    val fields = remember { dialog.margins.map { mutableStateOf(String.format(Locale.ROOT, "%.1f", it / MM)) } }
    val values = fields.map { it.value.replace(',', '.').toFloatOrNull() }
    AlertDialog(
        onDismissRequest = close,
        title = { Text("Crop") },
        text = {
            Column {
                Text("Cut from the edges of ${countText(dialog.uids.size, "page")}, in mm:")
                for ((i, name) in names.withIndex()) {
                    OutlinedTextField(
                        value = fields[i].value,
                        onValueChange = { fields[i].value = it },
                        label = { Text(name) },
                        singleLine = true,
                        isError = values[i] == null || values[i]!! < 0,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        modifier = Modifier.fillMaxWidth().padding(top = 4.dp),
                    )
                }
                Text(
                    "A plain export only hides what you crop. A redacted export deletes it.",
                    Modifier.padding(top = 8.dp),
                )
            }
        },
        confirmButton = {
            TextButton(
                onClick = { model.crop(dialog.uids, values.map { it!! * MM }) },
                enabled = values.all { it != null && it >= 0 },
            ) { Text("Crop") }
        },
        dismissButton = {
            Row {
                TextButton(onClick = { fields.forEach { it.value = "0" } }) { Text("Reset") }
                TextButton(onClick = close) { Text("Cancel") }
            }
        },
    )
}

@Composable
fun BusyDialog(busy: Busy) {
    AlertDialog(
        onDismissRequest = {},
        properties = DialogProperties(dismissOnBackPress = false, dismissOnClickOutside = false),
        title = { Text(busy.title) },
        text = {
            Column {
                if (busy.total > 0) {
                    LinearProgressIndicator(progress = { busy.done.toFloat() / busy.total }, modifier = Modifier.fillMaxWidth())
                } else {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                }
                if (busy.what.isNotEmpty()) Text(busy.what, Modifier.padding(top = 8.dp))
            }
        },
        confirmButton = {
            busy.listener?.let { listener ->
                TextButton(onClick = { listener.cancelled = true }) { Text("Cancel") }
            }
        },
    )
}

/** Name a group and tick which texts are in it. */
@Composable
private fun GroupDialog(model: MainViewModel, group: GroupRow?, close: () -> Unit) {
    val state = model.state
    var name by remember { mutableStateOf(group?.name ?: "") }
    var chosen by remember { mutableStateOf(state.rules.filter { group != null && it.group == group.id }.map { it.id }.toSet()) }
    val taken = state.groups.any { it.id != group?.id && it.name.equals(name.trim(), ignoreCase = true) }
    AlertDialog(
        onDismissRequest = close,
        title = { Text(if (group == null) "New group" else "Change group") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text("Name of the group") },
                    singleLine = true,
                    isError = taken,
                    supportingText = if (taken) ({ Text("There is already a group with that name.") }) else null,
                )
                if (state.rules.isNotEmpty()) {
                    Text("Texts in this group", Modifier.padding(top = 12.dp), style = MaterialTheme.typography.labelLarge)
                }
                for (rule in state.rules) {
                    val toggle = { chosen = if (rule.id in chosen) chosen - rule.id else chosen + rule.id }
                    Row(Modifier.fillMaxWidth().clickable(onClick = toggle), verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = rule.id in chosen, onCheckedChange = { toggle() })
                        Column {
                            Text(rule.title, maxLines = 2)
                            state.groups.find { it.id == rule.group && it.id != group?.id }?.let {
                                Text("Now in ${it.name}", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
                if (group != null) {
                    TextButton(onClick = { model.removeGroup(group.id) }) { Text("Remove group, keep its texts") }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = { model.saveGroup(group?.id ?: "", name, chosen) }, enabled = name.isNotBlank() && !taken) { Text("Save") }
        },
        dismissButton = { TextButton(onClick = close) { Text("Cancel") } },
    )
}
