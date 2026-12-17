package it.vela.xdcc.data

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.json.Json

/** Access to server profiles with transparent encryption of secrets. */
class ServerRepository(
    private val dao: ServerProfileDao,
    private val cipher: SecretCipher,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val json = Json { ignoreUnknownKeys = true }

    /** List without decrypted secrets: the list UI does not need them. */
    fun observeProfiles(): Flow<List<ServerProfile>> = dao.observeAll().map { list -> list.map { it.toModel(withSecrets = false) } }

    suspend fun get(id: Long): ServerProfile? = dao.get(id)?.toModel(withSecrets = true)

    /** Profile with the same host (case-insensitive comparison), without decrypted secrets. */
    suspend fun findByHost(host: String): ServerProfile? = dao.byHost(host.trim())?.toModel(withSecrets = false)

    suspend fun save(p: ServerProfile): Long {
        require(ServerProfileValidator.validate(p).isEmpty()) { "invalid profile" }
        val secrets = p.secrets
        val blob = if (secrets == ProfileSecrets()) null
        else cipher.encrypt(json.encodeToString(ProfileSecrets.serializer(), secrets).toByteArray(Charsets.UTF_8))
        val entity = ServerProfileEntity(
            id = p.id,
            name = p.name.trim(),
            host = p.host.trim(),
            port = p.port,
            tls = p.tls,
            nick = p.nick?.trim()?.ifEmpty { null },
            altNick = p.altNick?.trim()?.ifEmpty { null },
            username = p.username.trim(),
            realname = p.realname.trim(),
            saslAccount = p.saslAccount?.trim()?.ifEmpty { null },
            autoJoin = p.autoJoin.joinToString("\n"),
            secretsBlob = blob,
            createdAt = if (p.id == 0L) clock() else dao.get(p.id)?.createdAt ?: clock(),
            origin = p.origin,
        )
        return if (p.id == 0L) dao.insert(entity) else {
            dao.update(entity)
            p.id
        }
    }

    suspend fun delete(id: Long) {
        dao.get(id)?.let { dao.delete(it) }
    }

    private fun ServerProfileEntity.toModel(withSecrets: Boolean) = ServerProfile(
        id = id, name = name, host = host, port = port, tls = tls, nick = nick, altNick = altNick,
        username = username, realname = realname, saslAccount = saslAccount,
        autoJoin = autoJoin.split('\n').filter { it.isNotBlank() },
        origin = origin,
        secrets = if (withSecrets && secretsBlob != null) {
            json.decodeFromString(ProfileSecrets.serializer(), String(cipher.decrypt(secretsBlob), Charsets.UTF_8))
        } else ProfileSecrets(),
    )
}
