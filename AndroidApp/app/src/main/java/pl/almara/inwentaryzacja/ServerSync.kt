package pl.almara.inwentaryzacja

import android.content.Context
import android.os.Build
import android.util.Base64
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Data
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONObject
import java.time.OffsetDateTime
import java.util.UUID
import java.util.concurrent.TimeUnit

object ServerSync {
    private val connected = mutableSetOf<List<String>>()
    @Synchronized
    fun perform(context: Context, refreshData: Boolean = true, automaticRwOnly: Boolean = false,
                rwId: String? = null,
                stopped: () -> Boolean = { false }): Boolean {
        val urls = Settings.serverUrls(context)
        if (urls.isEmpty()) return true
        val routes = ServerRoutes(urls)
        val errors = mutableListOf<String>()
        fun connectionFailed(error: Exception) {
            if (error is java.io.IOException || error is ServerApiException && (error.status == 408 || error.status >= 500))
                connected.remove(urls)
        }
        fun active() = !stopped() && Settings.serverUrls(context) == urls
        val registeredRoutes = mutableSetOf<String>()
        fun register(api: ServerApi, url: String) {
            check(active())
            if (url in registeredRoutes) return
            val identity = DocumentNumbering.identity(context)
            val body = JSONObject().put("installationId", identity.installationId)
                .put("deviceName", Build.MANUFACTURER + " " + Build.MODEL)
                .put("deviceKey", DocumentNumbering.deviceKey(context)).put("counters", DocumentNumbering.counters(context)).toString().toByteArray(Charsets.UTF_8)
            val response = api.request("POST", "/devices/register", body)
            check(active())
            val rawNumber = response.get("phoneNumber")
            require(rawNumber is Number)
            val phoneNumber = rawNumber.toString().toBigDecimal().intValueExact()
            DocumentNumbering.register(context, response.getString("installationId"), phoneNumber, url,
                response.getJSONObject("counters"), response.getBoolean("recoveryRequired"))
            registeredRoutes.add(url)
        }
        var registered = false
        try {
            routes.call { api, url -> register(api, url) }
            registered = true
        } catch (error: Exception) { connectionFailed(error); errors.add(context.getString(R.string.server_registration_failed) + ": " + reason(context, error)) }

        if (registered && active()) {
            try { DocumentRecovery.restore(context, routes, ::active) }
            catch (error: Exception) { connectionFailed(error); errors.add(context.getString(R.string.server_recovery_failed) + ": " + reason(context, error)) }
        }

        val reconnected = rwId == null && registered && connected.add(urls)
        if (rwId == null && (refreshData || reconnected)) {
            if (!active()) return true
            try {
                val catalog = routes.call { api, _ -> MaterialCatalog.parse(api.request("GET", "/catalogue")) }
                if (!active()) return true
                CatalogStore.replace(context, catalog)
            } catch (error: Exception) { connectionFailed(error); errors.add(context.getString(R.string.server_catalog_failed) + ": " + reason(context, error)) }

            if (!active()) return true
            try {
                val rules = routes.call { api, _ -> LabelRules.parse(api.request("GET", "/label-rules")) }
                if (!active()) return true
                LabelRuleStore.replace(context, rules)
            } catch (error: Exception) { connectionFailed(error); errors.add(context.getString(R.string.server_rules_failed) + ": " + reason(context, error)) }

        }

        if (registered && active() && !DocumentNumbering.recoveryPending(context)) {
            val identity = DocumentNumbering.identity(context)
            val pendingPz = if (automaticRwOnly || rwId != null) emptyList() else
                PzStore.list(context).filter { it.approved && !PzBackupStore.isBackedUp(context, it.id) }
            for (doc in pendingPz) {
                if (!active()) return true
                try {
                    val pdf = PzPdf.build(context, doc)
                    val bytes = pdf.readBytes()
                    val payload = JSONObject().put("installationId", identity.installationId)
                        .put("phoneNumber", identity.phoneNumber).put("document", PzJson.document(doc))
                        .put("pdf", JSONObject().put("fileName", PzPdf.fileName(doc))
                            .put("sha256", Digests.sha256(bytes)).put("contentBase64", Base64.encodeToString(bytes, Base64.NO_WRAP)))
                        .toString().toByteArray(Charsets.UTF_8)
                    val sha256 = Digests.sha256(payload)
                    val response = routes.call { api, url ->
                        register(api, url)
                        LabelPhotos.upload(context, doc, api, url)
                        api.request("PUT", "/pz/" + doc.id + "/backup", payload)
                    }
                    require(response.getString("documentId") == doc.id && response.getString("sha256") == sha256)
                    val storedAt = response.getString("storedAt")
                    OffsetDateTime.parse(storedAt)
                    if (!active()) return true
                    PzBackupStore.acknowledge(context, doc.id, urls.first(), sha256, storedAt)
                } catch (error: Exception) {
                    connectionFailed(error)
                    if (!active()) return true
                    val message = reason(context, error)
                    DocumentBackups.failed(context, "PZ", doc.id, urls.first(), message)
                    errors.add(context.getString(R.string.server_backup_failed) + " (" + doc.number + "): " + message)
                }
            }
            val rwDocuments = if (rwId == null) RwStore.list(context) else listOfNotNull(RwStore.get(context, rwId))
            val pendingRw = rwDocuments.filter {
                it.number.isNotEmpty() && (!automaticRwOnly || it.autoApproved) &&
                    !DocumentBackups.isBackedUp(context, "RW", it.id)
            }
            for (doc in pendingRw) {
                if (!active()) return true
                try {
                    val pdf = RwPdf.attachment(context, doc)
                    val payload = JSONObject().put("installationId", identity.installationId)
                        .put("phoneNumber", identity.phoneNumber).put("document", JSONObject(RwStore.toJson(doc)))
                        .put("pdf", pdf)
                        .toString().toByteArray(Charsets.UTF_8)
                    val hash = Digests.sha256(payload)
                    val response = routes.call { api, url -> register(api, url); api.request("PUT", "/rw/" + doc.id + "/backup", payload) }
                    require(response.getString("documentId") == doc.id && response.getString("sha256") == hash)
                    val storedAt = response.getString("storedAt")
                    OffsetDateTime.parse(storedAt)
                    if (!active()) return true
                    DocumentBackups.acknowledge(context, "RW", doc.id, checkNotNull(routes.activeUrl), hash, storedAt,
                        pdfSha256 = pdf.getString("sha256"))
                } catch (error: Exception) {
                    connectionFailed(error)
                    if (!active()) return true
                    val message = reason(context, error)
                    DocumentBackups.failed(context, "RW", doc.id, urls.first(), message)
                    errors.add(context.getString(R.string.server_rw_backup_failed) + " (" + doc.number + "): " + message)
                }
            }
        }
        if (active() && rwId == null) Settings.setSyncResult(context, PzSummary.now(), errors.joinToString("\n"))
        return errors.isEmpty()
    }

    internal fun reason(context: Context, error: Throwable): String = when (error) {
        is ServerApiException -> error.message.orEmpty()
        is java.io.IOException -> context.getString(R.string.server_unreachable)
        else -> context.getString(R.string.server_invalid_response)
    }
}

class ServerSyncWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val synced = ServerSync.perform(applicationContext,
            refreshData = inputData.getBoolean("refresh_reference_data", false),
            automaticRwOnly = inputData.getBoolean("automatic_rw_only", false),
            rwId = inputData.getString("rw_id")) { isStopped }
        return if (synced) Result.success() else Result.retry()
    }
}

object SyncScheduler {
    fun start(context: Context) {
        val periodic = PeriodicWorkRequest.Builder(ServerSyncWorker::class.java, 1, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork("warehouse-periodic-sync", ExistingPeriodicWorkPolicy.KEEP, periodic)
        if (Settings.serverUrls(context).isNotEmpty()) request(context, refreshData = true)
    }

    fun request(context: Context, replace: Boolean = false, refreshData: Boolean = false,
                automaticRwOnly: Boolean = false, rwId: String? = null): UUID {
        val builder = OneTimeWorkRequest.Builder(ServerSyncWorker::class.java)
            .setInputData(Data.Builder().putBoolean("refresh_reference_data", refreshData)
                .putBoolean("automatic_rw_only", automaticRwOnly).putString("rw_id", rwId).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
        if (automaticRwOnly || rwId != null)
            builder.setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        val work = builder.build()
        val name = when {
            rwId != null -> "warehouse-rw-sync-$rwId"
            automaticRwOnly -> "warehouse-auto-rw-sync"
            else -> "warehouse-sync"
        }
        WorkManager.getInstance(context).enqueueUniqueWork(name,
            if (replace || refreshData) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP, work)
        return work.id
    }
}
