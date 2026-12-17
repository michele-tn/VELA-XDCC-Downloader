package it.vela.xdcc.data

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Fts4
import androidx.room.FtsOptions
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * Kind of search source configured by the user (announce channel, packlist URL,
 * imported file; M6_DESIGN §0: global index endpoint and imported snapshots;
 * D-051: results of live searches on PW Search Engine). Stored as text: adding
 * a kind needs no schema migration.
 */
enum class SourceKind {
    CHANNEL_ANNOUNCE, PACKLIST_URL, FILE_IMPORT, GLOBAL_ENDPOINT, GLOBAL_SNAPSHOT, GLOBAL_LIVE;

    val isGlobal: Boolean get() = this == GLOBAL_ENDPOINT || this == GLOBAL_SNAPSHOT || this == GLOBAL_LIVE

    companion object {
        val GLOBAL_NAMES: List<String> = listOf(GLOBAL_ENDPOINT.name, GLOBAL_SNAPSHOT.name, GLOBAL_LIVE.name)
        fun isGlobal(kind: String): Boolean = kind in GLOBAL_NAMES
    }
}

@Entity(tableName = "sources")
data class SourceEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val kind: String,
    /** Server profile (network) the source's packs belong to. */
    @ColumnInfo(name = "profile_id") val profileId: Long,
    val network: String,
    /** Channel to read announces from or where the bot accepts requests; "" if none. */
    val channel: String,
    /** Bot of the packlist/file; "" for announces (the bot is the sender). */
    val bot: String,
    val url: String,
    val label: String,
    val enabled: Boolean,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "last_attempt_at") val lastAttemptAt: Long?,
    @ColumnInfo(name = "last_success_at") val lastSuccessAt: Long?,
    @ColumnInfo(name = "last_error") val lastError: String?,
    @ColumnInfo(name = "pack_count") val packCount: Int,
)

/**
 * Indexed pack (CONTRACTS §2, §7). Natural key (network, channel,
 * bot, number): the upsert updates the record and `last_seen_at`. A missing
 * channel is stored as "" (in a SQLite UNIQUE index NULLs do not
 * collide and would produce duplicates).
 */
@Entity(
    tableName = "packs",
    indices = [
        Index(value = ["profile_id", "channel", "bot_key", "pack_number"], unique = true),
        Index(value = ["source_id"]),
        Index(value = ["last_seen_at"]),
    ],
)
data class PackEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "source_id") val sourceId: Long,
    @ColumnInfo(name = "profile_id") val profileId: Long,
    val network: String,
    val channel: String,
    val bot: String,
    @ColumnInfo(name = "bot_key") val botKey: String,
    @ColumnInfo(name = "pack_number") val packNumber: Int,
    val name: String,
    @ColumnInfo(name = "norm_name") val normName: String,
    @ColumnInfo(name = "size_bytes") val sizeBytes: Long?,
    val gets: Int?,
    val type: String,
    val quality: String?,
    val languages: String,
    @ColumnInfo(name = "first_seen_at") val firstSeenAt: Long,
    @ColumnInfo(name = "last_seen_at") val lastSeenAt: Long,
)

/**
 * Full-text index on the name. External-content FTS4 (Room maintains the
 * sync triggers): FTS5 is not guaranteed in the Android system
 * SQLite and Room only annotates FTS3/FTS4 (DECISIONS D-018).
 */
@Fts4(contentEntity = PackEntity::class, tokenizer = FtsOptions.TOKENIZER_UNICODE61)
@Entity(tableName = "packs_fts")
data class PackFts(
    @PrimaryKey @ColumnInfo(name = "rowid") val rowId: Long,
    val name: String,
)

@Entity(tableName = "downloads", indices = [Index(value = ["state"])])
data class DownloadEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "network_id") val networkId: String,
    @ColumnInfo(name = "server_name") val serverName: String,
    val channel: String?,
    val bot: String,
    val pack: Int,
    @ColumnInfo(name = "listed_name") val listedName: String?,
    @ColumnInfo(name = "listed_size") val listedSize: Long?,
    val state: String,
    @ColumnInfo(name = "file_name") val fileName: String?,
    val size: Long?,
    val offset: Long,
    @ColumnInfo(name = "queue_position") val queuePosition: Int?,
    @ColumnInfo(name = "error_code") val errorCode: String?,
    @ColumnInfo(name = "error_detail") val errorDetail: String?,
    val attempts: Int,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
    @ColumnInfo(name = "result_ref") val resultRef: String?,
)

/** Diagnostic log of transitions (CONTRACTS §1), with rotation. */
@Entity(tableName = "download_log", indices = [Index(value = ["download_id"])])
data class DownloadLogEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "download_id") val downloadId: Long,
    @ColumnInfo(name = "from_state") val fromState: String,
    val event: String,
    @ColumnInfo(name = "to_state") val toState: String?,
    @ColumnInfo(name = "at_ms") val atMs: Long,
    val note: String?,
)

/** Search result row (pack + computed flags). */
data class PackRow(
    val id: Long,
    @ColumnInfo(name = "source_id") val sourceId: Long,
    @ColumnInfo(name = "profile_id") val profileId: Long,
    val network: String,
    val channel: String,
    val bot: String,
    @ColumnInfo(name = "pack_number") val packNumber: Int,
    val name: String,
    @ColumnInfo(name = "norm_name") val normName: String,
    @ColumnInfo(name = "size_bytes") val sizeBytes: Long?,
    val gets: Int?,
    val type: String,
    val quality: String?,
    val languages: String,
    @ColumnInfo(name = "first_seen_at") val firstSeenAt: Long,
    @ColumnInfo(name = "last_seen_at") val lastSeenAt: Long,
)
