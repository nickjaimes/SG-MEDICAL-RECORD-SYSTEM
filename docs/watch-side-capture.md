# Watch-Side Capture

This is the on-device half that produces what the simulator fakes. Health Services' passive monitoring gives you background PPG-derived HR/SpO2 without holding a workout session.

## Wear OS sketch

```kotlin
// Wear OS — app/src/main/java/sg/medical/watch/VitalsService.kt
class VitalsService : PassiveListenerService() {

    private val outbox = SampleOutbox()   // Room-backed queue, survives Doze

    override fun onNewDataPointsReceived(dataPoints: DataPointContainer) {
        dataPoints.heartRateData.lastOrNull()?.let { hr ->
            outbox.enqueue(Sample("8867-4", hr.value.toDouble(), "beats/min",
                                  hr.timeDurationFromBoot, hr.accuracy))
        }
        dataPoints.oxygenSaturationData.lastOrNull()?.let { spo2 ->
            outbox.enqueue(Sample("2708-6", spo2.percent.toDouble(), "%",
                                  spo2.timeDurationFromBoot, spo2.accuracy))
        }
        SyncWorker.schedule(context = this, delay = 30.seconds)
    }
}

// Pairing: the ward tablet shows a QR containing the device_id + one-time
// api_key. The watch stores the key in the Android Keystore (StrongBox if
// available) and never writes it to plain storage.
```

## watchOS equivalent

For watchOS the equivalent is HKAnchoredObjectQuery on .heartRate, .oxygenSaturation, and .bodyTemperature, buffered locally and flushed over WatchConnectivity to the companion app or via URLSession in direct mode.

## Battery and data budget

Sample PPG at the sensor's native rate, but only transmit aggregates — 1-minute means plus min/max per code. That cuts radio time by ~95% versus per-beat uploads while preserving everything clinically actionable. Store the raw waveform on-device for 48h in case a clinician requests it.
