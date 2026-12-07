package sg.medical.watch

import android.content.Context
import androidx.room.*
import kotlinx.coroutines.flow.Flow

@Entity(tableName = "sample_outbox")
data class Sample(
    @PrimaryKey val sampleUuid: String,
    val code: String,
    val value: Double,
    val unit: String,
    val effectiveTimeMs: Long,
    val sent: Boolean = false,
)

@Dao
interface SampleDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(s: Sample)

    @Query("SELECT * FROM sample_outbox WHERE sent = 0 ORDER BY effectiveTimeMs LIMIT :n")
    suspend fun pending(n: Int = 200): List<Sample>

    @Query("UPDATE sample_outbox SET sent = 1 WHERE sampleUuid IN (:ids)")
    suspend fun markSent(ids: List<String>)

    @Query("DELETE FROM sample_outbox WHERE sent = 1 AND effectiveTimeMs < :cutoff")
    suspend fun prune(cutoff: Long)                       // 48h retention

    @Query("SELECT COUNT(*) FROM sample_outbox WHERE sent = 0")
    fun pendingCount(): Flow<Int>
}

@Database(entities = [Sample::class], version = 1, exportSchema = true)
abstract class SampleOutbox : RoomDatabase() {
    abstract fun dao(): SampleDao
    companion object {
        @Volatile private var INSTANCE: SampleOutbox? = null
        fun get(ctx: Context): SampleOutbox = INSTANCE ?: synchronized(this) {
            INSTANCE ?: Room.databaseBuilder(ctx, SampleOutbox::class.java, "outbox.db")
                .fallbackToDestructiveMigration()
                .build().also { INSTANCE = it }
        }
    }
}
