package app.breadknife

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Updates from GitHub releases. This is the app's only network use: it asks GitHub for the
 * latest release and downloads its APK. No document, rule or page data is ever sent.
 * Android installs the APK only when it is signed with the same key as the installed app.
 */
object Updater {
    const val REPO = "Loafean/DocKnife"
    const val RELEASES_PAGE = "https://github.com/$REPO/releases"
    private const val LATEST = "https://api.github.com/repos/$REPO/releases/latest"
    private const val PREFS = "updates"
    private const val AUTO = "auto"
    private const val LAST_CHECK = "last_check"
    private const val DAY_MS = 20L * 60 * 60 * 1000

    data class Release(
        val version: String,
        val apkUrl: String,
        val size: Long,
        /** Lower-case hex SHA-256 that GitHub reports for the asset, when it does. */
        val sha256: String?,
        val notes: String,
    )

    fun autoCheck(context: Context): Boolean = prefs(context).getBoolean(AUTO, true)

    fun setAutoCheck(context: Context, on: Boolean) = prefs(context).edit().putBoolean(AUTO, on).apply()

    /** True when automatic checks are on and the last one was long enough ago. */
    fun checkDue(context: Context): Boolean =
        autoCheck(context) && System.currentTimeMillis() - prefs(context).getLong(LAST_CHECK, 0) > DAY_MS

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** The latest release, or null when there is none with an APK. Throws IOException when offline. */
    suspend fun latest(context: Context): Release? = withContext(Dispatchers.IO) {
        val connection = (URL(LATEST).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 15_000
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("User-Agent", "DocKnife-update-check")
        }
        try {
            when (connection.responseCode) {
                HttpURLConnection.HTTP_OK -> Unit
                HttpURLConnection.HTTP_NOT_FOUND -> return@withContext null
                else -> throw IOException("GitHub answered ${connection.responseCode}")
            }
            val json = JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
            prefs(context).edit().putLong(LAST_CHECK, System.currentTimeMillis()).apply()
            parse(json)
        } finally {
            connection.disconnect()
        }
    }

    internal fun parse(json: JSONObject): Release? {
        if (json.optBoolean("draft") || json.optBoolean("prerelease")) return null
        val assets = json.optJSONArray("assets") ?: return null
        for (i in 0 until assets.length()) {
            val asset = assets.getJSONObject(i)
            if (!asset.optString("name").endsWith(".apk")) continue
            val digest = asset.optString("digest").takeIf { it.startsWith("sha256:") }?.removePrefix("sha256:")?.lowercase()
            return Release(
                version = json.optString("tag_name").removePrefix("v"),
                apkUrl = asset.getString("browser_download_url"),
                size = asset.optLong("size"),
                sha256 = digest,
                notes = json.optString("body").trim(),
            )
        }
        return null
    }

    /** "0.2.0" is newer than "0.1.10"; anything that isn't numbers counts as 0. */
    fun isNewer(candidate: String, current: String): Boolean {
        val a = candidate.split('.').map { it.toIntOrNull() ?: 0 }
        val b = current.split('.').map { it.toIntOrNull() ?: 0 }
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }
            val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    /** Downloads the APK into the app's cache, checking its size and checksum. */
    suspend fun download(context: Context, release: Release, listener: ProgressListener): File = withContext(Dispatchers.IO) {
        val folder = File(context.cacheDir, "update").apply { deleteRecursively(); mkdirs() }
        val target = File(folder, "docknife-${release.version}.apk")
        val connection = (URL(release.apkUrl).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 30_000
            setRequestProperty("User-Agent", "DocKnife-update-check")
        }
        val digest = MessageDigest.getInstance("SHA-256")
        try {
            if (connection.responseCode != HttpURLConnection.HTTP_OK) throw IOException("GitHub answered ${connection.responseCode}")
            val total = release.size.takeIf { it > 0 } ?: connection.contentLengthLong
            var done = 0L
            var reported = 0L
            connection.inputStream.use { input ->
                target.outputStream().use { output ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        if (listener.cancelled) throw UpdateCancelled()
                        val n = input.read(buffer)
                        if (n < 0) break
                        output.write(buffer, 0, n)
                        digest.update(buffer, 0, n)
                        done += n
                        if (done - reported < 1_000_000) continue
                        reported = done
                        listener.step(done.toInt() / 1024, (total / 1024).toInt(), "${done / 1_000_000} of ${total / 1_000_000} MB")
                    }
                }
            }
            if (release.size > 0 && done != release.size) throw IOException("The download is incomplete.")
            val hex = digest.digest().joinToString("") { "%02x".format(it) }
            if (release.sha256 != null && hex != release.sha256) throw IOException("The download is damaged (checksum differs).")
            target
        } catch (e: Exception) {
            target.delete()
            throw e
        } finally {
            connection.disconnect()
        }
    }

    /** Whether the user has let this app install updates ("Install unknown apps"). */
    fun mayInstall(context: Context): Boolean =
        Build.VERSION.SDK_INT < 26 || context.packageManager.canRequestPackageInstalls()

    fun installPermissionScreen(context: Context): Intent =
        if (Build.VERSION.SDK_INT >= 26) Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))
        else Intent(Settings.ACTION_SECURITY_SETTINGS)

    /** Hands the APK to Android's installer, which asks the user to confirm. */
    fun install(context: Context, apk: File) {
        val installer = context.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(context.packageName)
            if (Build.VERSION.SDK_INT >= 31) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            apk.inputStream().use { input ->
                session.openWrite("docknife.apk", 0, apk.length()).use { output ->
                    input.copyTo(output)
                    session.fsync(output)
                }
            }
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val done = PendingIntent.getBroadcast(context, id, Intent(context, InstallResult::class.java), flags)
            session.commit(done.intentSender)
        }
    }
}

class UpdateCancelled : Exception("Cancelled")

/** Android's answer to an install: shows its confirmation screen, or reports a failure. */
class InstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                else intent.getParcelableExtra(Intent.EXTRA_INTENT)
                confirm?.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)?.let { runCatching { context.startActivity(it) } }
            }
            PackageInstaller.STATUS_SUCCESS -> Unit // The app restarts as the new version.
            else -> {
                val message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "unknown reason"
                InstallProblems.report("The update could not be installed: $message")
            }
        }
    }
}

/** Passes an install failure from the receiver to the screen. */
object InstallProblems {
    @Volatile var listener: ((String) -> Unit)? = null
    fun report(message: String) { listener?.invoke(message) }
}
