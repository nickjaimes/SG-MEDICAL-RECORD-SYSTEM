package sg.medical.watch

import android.content.Context
import androidx.work.*
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.time.Duration
import java.util.*

class SyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val outbox = SampleOutbox.get(applicationContext)
        val batch = outbox.dao().pending(200)
        if (batch.isEmpty()) return@withContext Result.success()

        val creds = Credentials.load(applicationContext) ?: return@withContext Result.failure()
        val nowIso = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
            .apply { timeZone = TimeZone.getTimeZone("UTC") }.format(Date())

        val samples = JSONArray().apply {
            batch.forEach {
                put(JSONObject().apply {
                    put("sample_uuid", it.sampleUuid)
                    put("code", it.code)
                    put("value", it.value)
                    put("unit", it.unit)
                    put("effective_time", SimpleDateFormat(
                        "yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply {
                        timeZone = TimeZone.getTimeZone("UTC") }
                        .format(Date(it.effectiveTimeMs)))
                })
            }
        }
        val body = JSONObject().put("samples", samples)
            .toString().toRequestBody("application/json".toMediaType())

        val req = Request.Builder()
            .url("https://sg-medical.example.sg/api/v1/devices/${creds.deviceId}/vitals")
            .addHeader("X-Device-Id", creds.deviceId)
            .addHeader("X-Api-Key", creds.apiKey)
            .addHeader("X-Timestamp", nowIso)
            .post(body).build()

        runCatching { OkHttpClient().newCall(req).execute() }
            .onSuccess { resp ->
                when {
                    resp.isSuccessful -> {
                        outbox.dao().markSent(batch.map { it.sampleUuid })
                        outbox.dao().prune(System.currentTimeMillis() - 48 * 3600_000)
                        if (resp.code() == 207) return@withContext Result.retry()
                    }
                    resp.code() in 400..499 -> return@withContext Result.failure()  // bad creds
                    else -> return@withContext Result.retry()
                }
            }
            .onFailure { return@withContext Result.retry() }

        Result.success()
    }

    companion object {
        private const val ONCE = "sg-med-sync-once"
        private const val PERIODIC = "sg-med-sync-periodic"

        fun scheduleOnce(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniqueWork(
                ONCE, ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<SyncWorker>()
                    .setConstraints(networkConstraint())
                    .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, Duration.ofSeconds(15))
                    .build())
        }

        fun schedulePeriodic(ctx: Context) {
            WorkManager.getInstance(ctx).enqueueUniquePeriodicWork(
                PERIODIC, ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<SyncWorker>(Duration.ofMinutes(5))
                    .setConstraints(networkConstraint())
                    .build())
        }

        private fun networkConstraint() = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED).build()
    }
}

data class Credentials(val deviceId: String, val apiKey: String) {
    companion object { fun load(ctx: Context): Credentials? { /* Keystore read */ return null } }
}
