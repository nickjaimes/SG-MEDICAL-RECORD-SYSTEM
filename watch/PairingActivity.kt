package sg.medical.watch

import android.os.Bundle
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.lifecycle.lifecycleScope
import com.google.android.gms.wearable.Wearable
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

class PairingActivity : ComponentActivity() {

    private val scanLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            result.data?.getStringExtra("SCAN_RESULT")?.let { payload ->
                lifecycleScope.launch { completePairing(payload) }
            }
        }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        // In production: launch CameraX barcode scanner. Sketch omits UI.
        // The ward tablet renders a QR containing {"device_id","api_key","patient_id"}
    }

    private suspend fun completePairing(payload: String) {
        val json = JSONObject(payload)
        val key = deriveKey()
        storeSecret(key, "device_id", json.getString("device_id").toByteArray())
        storeSecret(key, "api_key",   json.getString("api_key").toByteArray())
        storeSecret(key, "patient_id", json.getString("patient_id").toByteArray())

        Toast.makeText(this, "Paired. Monitoring started.", Toast.LENGTH_SHORT).show()
        VitalsService.start(this)          // foreground service
        SyncWorker.schedulePeriodic(this)
        finish()
    }

    /** AES-256 key sealed in Android Keystore (StrongBox if available). */
    private fun deriveKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry("sg_med_key", null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        kg.init(
            KeyGenParameterSpec.Builder("sg_med_key",
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setUserAuthenticationRequired(false)
                .build()
        )
        return kg.generateKey()
    }

    private fun storeSecret(key: SecretKey, alias: String, value: ByteArray) {
        // AES/GCM wrap, write iv+ciphertext to EncryptedSharedPreferences.
        // Omitted here; standard androidx.security.crypto pattern.
    }
}
