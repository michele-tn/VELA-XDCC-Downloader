package it.vela.xdcc.data

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface ServerProfileDao {
    @Query("SELECT * FROM server_profiles ORDER BY name COLLATE NOCASE")
    fun observeAll(): Flow<List<ServerProfileEntity>>

    @Query("SELECT * FROM server_profiles WHERE id = :id")
    suspend fun get(id: Long): ServerProfileEntity?

    /** Profile with the same host (case-insensitive): reused when downloading a global result (M6_DESIGN §4). */
    @Query("SELECT * FROM server_profiles WHERE host = :host COLLATE NOCASE ORDER BY id LIMIT 1")
    suspend fun byHost(host: String): ServerProfileEntity?

    @Insert
    suspend fun insert(profile: ServerProfileEntity): Long

    @Update
    suspend fun update(profile: ServerProfileEntity)

    @Delete
    suspend fun delete(profile: ServerProfileEntity)
}

/**
 * Room database. Every schema evolution has a versioned Migration
 * with a test (CONTRACTS §3); schema exported to `data/schemas`.
 * fallbackToDestructiveMigration forbidden.
 *
 * v1: server profiles. v2 (M2): sources, packs + FTS4 index, downloads and
 * transition log. v3 (M6): network/channel directory, global source
 * state, profile origin (M6_DESIGN §3, §4).
 */
@Database(
    entities = [
        ServerProfileEntity::class, SourceEntity::class, PackEntity::class, PackFts::class,
        DownloadEntity::class, DownloadLogEntity::class,
        DirectoryNetworkEntity::class, DirectoryChannelEntity::class, GlobalSourceEntity::class,
    ],
    version = 3,
    exportSchema = true,
)
abstract class VelaDatabase : RoomDatabase() {
    abstract fun serverProfiles(): ServerProfileDao
    abstract fun sources(): SourceDao
    abstract fun packs(): PackDao
    abstract fun downloads(): DownloadDao
    abstract fun directory(): DirectoryDao
    abstract fun globalSources(): GlobalSourceDao

    companion object {
        const val NAME = "vela.db"

        fun build(context: Context): VelaDatabase =
            Room.databaseBuilder(context.applicationContext, VelaDatabase::class.java, NAME)
                .addMigrations(Migrations.M1_2, Migrations.M2_3)
                .build()
    }
}
