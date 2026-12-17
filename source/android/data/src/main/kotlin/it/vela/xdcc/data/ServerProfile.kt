package it.vela.xdcc.data

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

/**
 * Server profile. No profile is preloaded: only the user creates them.
 * Secrets (server password, SASL password, channel keys, commands on
 * connect) live only in [secretsBlob], encrypted with an Android
 * Keystore key (CONTRACTS §2): never in clear text in the database.
 */
@Entity(tableName = "server_profiles")
data class ServerProfileEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val name: String,
    val host: String,
    val port: Int,
    val tls: Boolean,
    /** null = use the global identity (random nickname). */
    val nick: String?,
    @ColumnInfo(name = "alt_nick") val altNick: String?,
    val username: String,
    val realname: String,
    @ColumnInfo(name = "sasl_account") val saslAccount: String?,
    /** Channels to join on connect, one per line (names only; keys are secret). */
    @ColumnInfo(name = "auto_join") val autoJoin: String,
    @ColumnInfo(name = "secrets_blob") val secretsBlob: ByteArray?,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    /** [ProfileOrigin]: USER or DIRECTORY (created when downloading a global result, M6_DESIGN §4). */
    @ColumnInfo(defaultValue = "USER") val origin: String = ProfileOrigin.USER,
) {
    override fun equals(other: Any?): Boolean = other is ServerProfileEntity && other.id == id &&
        other.name == name && other.host == host && other.port == port && other.tls == tls &&
        other.nick == nick && other.altNick == altNick && other.username == username &&
        other.realname == realname && other.saslAccount == saslAccount && other.autoJoin == autoJoin &&
        (other.secretsBlob?.contentEquals(secretsBlob) ?: (secretsBlob == null)) && other.createdAt == createdAt && other.origin == origin

    override fun hashCode(): Int = arrayOf<Any?>(id, name, host, port, tls, nick, altNick, username, realname, saslAccount, autoJoin, createdAt, origin)
        .contentHashCode() * 31 + (secretsBlob?.contentHashCode() ?: 0)
}
