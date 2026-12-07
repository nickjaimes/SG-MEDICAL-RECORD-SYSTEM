package sg.medical.watch

import android.app.*
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.health.services.client.HealthServices
import androidx.health.services.client.PassiveListenerService
import androidx.health.services.client.data.DataPointContainer
import androidx.health.services.client.data.IntervalDataPoint
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.util.UUID

class VitalsService : PassiveListenerService() {

    private val scope = CoroutineScope(Dispatchers.IO)
    private lateinit var outbox: SampleOutbox

    override fun onCreate() {
        super.onCreate()
        outbox = SampleOutbox.get(this)
        startForeground(NOTIF_ID, buildNotification())
    }

    override fun onNewDataPointsReceived(dataPoints: DataPointContainer) {
        val now = System.currentTimeMillis()
        dataPoints.heartRateData.lastOrNull()?.let { enqueue("8867-4", it.value, "beats/min", now) }
        dataPoints.oxygenSaturationData.lastOrNull()?.let { enqueue("2708-6", it.percent, "%", now) }
        dataPoints.bodyTemperatureData.lastOrNull()?.let {
            enqueue("8310-5", it.degreesCelsius, "Cel", now)
        }
        SyncWorker.scheduleOnce(this)          // opportunistic flush
    }

    private fun enqueue(code: String, value: Double, unit: String, ts: Long) {
        scope.launch {
            outbox.insert(Sample(
                sampleUuid = UUID.randomUUID().toString(),
                code = code, value = value, unit = unit,
                effectiveTimeMs = ts,
            ))
        }
    }

    private fun buildNotification(): Notification {
        val ch = NotificationChannel("vitals", "Vitals monitoring",
                     NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
        return NotificationCompat.Builder(this, "vitals")
            .setContentTitle("SG Medical — monitoring")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setOngoing(true)
            .build()
    }

    companion object {
        private const val NOTIF_ID = 41
        fun start(ctx: Context) {
            ctx.startForegroundService(Intent(ctx, VitalsService::class.java))
            HealthServices.getClient(ctx).passiveMonitoringClient
                .setPassiveListenerServiceAsync(VitalsService::class.java)
        }
    }
}
