package it.vela.xdcc.data

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.RawQuery
import androidx.room.Update
import androidx.sqlite.db.SupportSQLiteQuery
import kotlinx.coroutines.flow.Flow

@Dao
interface SourceDao {
    @Query("SELECT * FROM sources ORDER BY created_at")
    fun observeAll(): Flow<List<SourceEntity>>

    @Query("SELECT * FROM sources ORDER BY created_at")
    suspend fun all(): List<SourceEntity>

    @Query("SELECT * FROM sources WHERE id = :id")
    suspend fun get(id: Long): SourceEntity?

    @Insert
    suspend fun insert(source: SourceEntity): Long

    @Update
    suspend fun update(source: SourceEntity)

    @Query("DELETE FROM sources WHERE id = :id")
    suspend fun delete(id: Long)
}

@Dao
interface PackDao {
    /** Bulk insert: -1 for rows already present on the natural key. */
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertOrIgnore(packs: List<PackEntity>): List<Long>

    /** Update on the natural key (native UPSERT absent: SQLite 3.22 on Android 10). */
    @Query(
        "UPDATE packs SET source_id = :sourceId, bot = :bot, name = :name, norm_name = :normName, " +
            "size_bytes = COALESCE(:sizeBytes, size_bytes), gets = COALESCE(:gets, gets), type = :type, quality = :quality, " +
            "languages = :languages, last_seen_at = :lastSeenAt " +
            "WHERE profile_id = :profileId AND channel = :channel AND bot_key = :botKey AND pack_number = :packNumber",
    )
    suspend fun updateByKey(
        sourceId: Long, bot: String, name: String, normName: String, sizeBytes: Long?, gets: Int?, type: String,
        quality: String?, languages: String, lastSeenAt: Long, profileId: Long, channel: String, botKey: String, packNumber: Int,
    ): Int

    @Query("SELECT COUNT(*) FROM packs WHERE source_id = :sourceId")
    suspend fun countForSource(sourceId: Long): Int

    @Query("SELECT COUNT(*) FROM packs")
    fun observeTotal(): Flow<Int>

    @Query("SELECT COUNT(*) FROM packs")
    suspend fun total(): Int

    /** Packs of the `LOCAL_SOURCES` corpus (user profiles, non-global sources). */
    @Query("SELECT COUNT(*) FROM packs WHERE profile_id > 0 AND source_id NOT IN (SELECT id FROM sources WHERE kind IN ('GLOBAL_ENDPOINT','GLOBAL_SNAPSHOT','GLOBAL_LIVE'))")
    fun observeLocalTotal(): Flow<Int>

    /** Delete of a global delta: only the record owned by the source (M6_DESIGN §3). */
    @Query("DELETE FROM packs WHERE source_id = :sourceId AND profile_id = :profileId AND lower(channel) = :channelKey AND bot_key = :botKey AND pack_number = :packNumber")
    suspend fun deleteGlobal(sourceId: Long, profileId: Long, channelKey: String, botKey: String, packNumber: Int): Int

    @Query("DELETE FROM packs WHERE source_id = :sourceId")
    suspend fun deleteForSource(sourceId: Long)

    @Query("DELETE FROM packs WHERE last_seen_at < :before")
    suspend fun deleteSeenBefore(before: Long): Int

    @RawQuery
    suspend fun search(query: SupportSQLiteQuery): List<PackRow>

    @RawQuery
    suspend fun count(query: SupportSQLiteQuery): Int
}

@Dao
interface DownloadDao {
    @Insert
    suspend fun insert(d: DownloadEntity): Long

    @Update
    suspend fun update(d: DownloadEntity)

    @Query("SELECT * FROM downloads ORDER BY created_at")
    suspend fun all(): List<DownloadEntity>

    @Query("DELETE FROM downloads WHERE id = :id")
    suspend fun delete(id: Long)

    @Insert
    suspend fun log(entry: DownloadLogEntity)

    @Query("SELECT * FROM download_log WHERE download_id = :id ORDER BY id")
    suspend fun logFor(id: Long): List<DownloadLogEntity>

    @Query("SELECT * FROM download_log ORDER BY id")
    suspend fun allLog(): List<DownloadLogEntity>

    /** Rotation: keeps only the last [keep] rows. */
    @Query("DELETE FROM download_log WHERE id <= (SELECT MAX(id) FROM download_log) - :keep")
    suspend fun trimLog(keep: Int)
}
