package it.vela.xdcc.data

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/** Provenance of a directory network or channel (M6_DESIGN §4). Precedence USER > LIST > FEED. */
enum class DirectoryOrigin(val rank: Int) {
    USER(3), LIST(2), FEED(1);

    companion object {
        fun of(s: String): DirectoryOrigin = entries.firstOrNull { it.name == s } ?: FEED

        /** Resulting origin: the higher-ranked one wins. */
        fun stronger(a: String, b: DirectoryOrigin): String = if (of(a).rank >= b.rank) a else b.name
    }
}

/** Origin of a server profile: created by the user or by the directory when downloading a global result. */
object ProfileOrigin {
    const val USER = "USER"
    const val DIRECTORY = "DIRECTORY"
}

/**
 * Directory network. `host_key` (lowercase host) is unique: one network per
 * host; the network of a user profile and that of a feed with the same host
 * coincide (M6_DESIGN §4: pack key and network mapping).
 */
@Entity(
    tableName = "directory_networks",
    indices = [Index(value = ["host_key"], unique = true), Index(value = ["profile_id"])],
)
data class DirectoryNetworkEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val name: String,
    val host: String,
    @ColumnInfo(name = "host_key") val hostKey: String,
    val port: Int,
    val tls: Boolean,
    val origin: String,
    @ColumnInfo(name = "profile_id") val profileId: Long?,
    val excluded: Boolean,
    /** Last successful LIST on this network (epoch ms): limit of one automatic LIST per 24 h. */
    @ColumnInfo(name = "last_list_at") val lastListAt: Long?,
    @ColumnInfo(name = "created_at") val createdAt: Long,
)

@Entity(
    tableName = "directory_channels",
    indices = [Index(value = ["network_id", "name_key"], unique = true)],
)
data class DirectoryChannelEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "network_id") val networkId: Long,
    val name: String,
    /** Lowercase ASCII name (case-insensitive channel comparison, consistent with SQLite's lower()). */
    @ColumnInfo(name = "name_key") val nameKey: String,
    val topic: String?,
    val users: Int?,
    val origin: String,
    val favorite: Boolean,
    val excluded: Boolean,
    /** Channel removed from the feed: marked, never deleted from the user's favorites. */
    @ColumnInfo(name = "removed_at") val removedAt: Long?,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/** Synchronization states of a global source (CONTRACTS §11). */
enum class GlobalSyncState { IDLE, CHECKING, DOWNLOADING, VALIDATING, APPLYING, ERROR_RETRYABLE, ERROR_FINAL, DISABLED }

/** Synchronization state of a `GLOBAL_ENDPOINT`/`GLOBAL_SNAPSHOT` source (M6_DESIGN §3). */
@Entity(tableName = "global_sources")
data class GlobalSourceEntity(
    @PrimaryKey @ColumnInfo(name = "source_id") val sourceId: Long,
    /** Manifest URL; "" for snapshots imported from a file. */
    @ColumnInfo(name = "manifest_url") val manifestUrl: String,
    val publisher: String?,
    val homepage: String?,
    val state: String,
    @ColumnInfo(name = "installed_version") val installedVersion: Long?,
    val etag: String?,
    @ColumnInfo(name = "last_modified") val lastModified: String?,
    @ColumnInfo(name = "last_check_at") val lastCheckAt: Long?,
    @ColumnInfo(name = "next_check_at") val nextCheckAt: Long?,
    /** Consecutive retryable errors (exponential backoff). */
    @ColumnInfo(name = "error_count") val errorCount: Int,
    @ColumnInfo(name = "bytes_last") val bytesLast: Long,
    @ColumnInfo(name = "bytes_month") val bytesMonth: Long,
    /** Month of [bytesMonth], "YYYY-MM": when the month changes the counter restarts from zero. */
    @ColumnInfo(name = "month_key") val monthKey: String,
    @ColumnInfo(name = "month_started_at") val monthStartedAt: Long?,
    @ColumnInfo(name = "last_error") val lastError: String?,
)

/** Directory network with channel count, for the UI. */
data class DirectoryNetworkRow(
    val id: Long,
    val name: String,
    val host: String,
    val port: Int,
    val tls: Boolean,
    val origin: String,
    @ColumnInfo(name = "profile_id") val profileId: Long?,
    val excluded: Boolean,
    @ColumnInfo(name = "last_list_at") val lastListAt: Long?,
    val channels: Int,
)
