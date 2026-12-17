package it.vela.xdcc.data

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface DirectoryDao {
    @Query(
        "SELECT n.id, n.name, n.host, n.port, n.tls, n.origin, n.profile_id, n.excluded, n.last_list_at, " +
            "(SELECT COUNT(*) FROM directory_channels c WHERE c.network_id = n.id) AS channels " +
            "FROM directory_networks n ORDER BY n.name COLLATE NOCASE",
    )
    fun observeNetworks(): Flow<List<DirectoryNetworkRow>>

    @Query("SELECT * FROM directory_networks ORDER BY id")
    suspend fun allNetworks(): List<DirectoryNetworkEntity>

    @Query("SELECT * FROM directory_networks WHERE id = :id")
    suspend fun network(id: Long): DirectoryNetworkEntity?

    @Query("SELECT * FROM directory_networks WHERE host_key = :hostKey")
    suspend fun networkByHost(hostKey: String): DirectoryNetworkEntity?

    @Query("SELECT * FROM directory_networks WHERE profile_id = :profileId ORDER BY id LIMIT 1")
    suspend fun networkByProfile(profileId: Long): DirectoryNetworkEntity?

    @Query("SELECT * FROM directory_networks WHERE name = :name COLLATE NOCASE ORDER BY id LIMIT 1")
    suspend fun networkByName(name: String): DirectoryNetworkEntity?

    @Insert
    suspend fun insertNetwork(n: DirectoryNetworkEntity): Long

    @Update
    suspend fun updateNetwork(n: DirectoryNetworkEntity)

    @Query("DELETE FROM directory_networks WHERE id = :id")
    suspend fun deleteNetwork(id: Long)

    @Query("UPDATE directory_networks SET excluded = :excluded WHERE id = :id")
    suspend fun setNetworkExcluded(id: Long, excluded: Boolean)

    @Query("UPDATE directory_networks SET last_list_at = :at WHERE id = :id")
    suspend fun setLastListAt(id: Long, at: Long)

    @Query("SELECT * FROM directory_channels WHERE network_id = :networkId AND name_key = :nameKey")
    suspend fun channel(networkId: Long, nameKey: String): DirectoryChannelEntity?

    @Query("SELECT * FROM directory_channels WHERE network_id = :networkId")
    suspend fun channelsOf(networkId: Long): List<DirectoryChannelEntity>

    @Query(
        "SELECT * FROM directory_channels WHERE network_id = :networkId AND name_key LIKE :pattern ESCAPE '\\' " +
            "ORDER BY favorite DESC, users IS NULL, users DESC, name_key",
    )
    fun observeChannels(networkId: Long, pattern: String): Flow<List<DirectoryChannelEntity>>

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertChannel(c: DirectoryChannelEntity): Long

    @Update
    suspend fun updateChannel(c: DirectoryChannelEntity)

    @Query("UPDATE directory_channels SET favorite = :favorite WHERE id = :id")
    suspend fun setFavorite(id: Long, favorite: Boolean)

    @Query("UPDATE directory_channels SET excluded = :excluded WHERE id = :id")
    suspend fun setChannelExcluded(id: Long, excluded: Boolean)

    @Query("DELETE FROM directory_channels WHERE network_id = :networkId")
    suspend fun deleteChannelsOf(networkId: Long)

    @Query("DELETE FROM directory_channels WHERE origin = 'FEED' AND favorite = 0")
    suspend fun deleteFeedChannels()

    @Query("SELECT COUNT(*) FROM directory_channels WHERE network_id = :networkId")
    suspend fun channelCount(networkId: Long): Int

    @Query("SELECT COUNT(*) FROM packs WHERE profile_id = :packProfileId")
    suspend fun packCountFor(packProfileId: Long): Int

    /** Channels included in GLOBALNET: networks and channels that are not excluded. */
    @Query(
        "SELECT COUNT(*) FROM directory_channels c JOIN directory_networks n ON n.id = c.network_id " +
            "WHERE n.excluded = 0 AND c.excluded = 0",
    )
    fun observeIncludedChannels(): Flow<Int>

    @Query("SELECT COUNT(*) FROM directory_networks WHERE excluded = 0")
    fun observeIncludedNetworks(): Flow<Int>

    @Query("SELECT COUNT(*) FROM directory_channels WHERE network_id = :networkId AND excluded = 0")
    fun observeIncludedChannelsOf(networkId: Long): Flow<Int>
}

@Dao
interface GlobalSourceDao {
    @Query("SELECT * FROM global_sources")
    fun observeAll(): Flow<List<GlobalSourceEntity>>

    @Query("SELECT * FROM global_sources")
    suspend fun all(): List<GlobalSourceEntity>

    @Query("SELECT * FROM global_sources WHERE source_id = :sourceId")
    suspend fun get(sourceId: Long): GlobalSourceEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun put(s: GlobalSourceEntity)

    @Query("DELETE FROM global_sources WHERE source_id = :sourceId")
    suspend fun delete(sourceId: Long)

    /** Intermediate states left over from a terminated process: they return to IDLE at startup (no synchronization is active). */
    @Query("UPDATE global_sources SET state = 'IDLE' WHERE state IN ('CHECKING','DOWNLOADING','VALIDATING','APPLYING')")
    suspend fun resetInterrupted()
}
