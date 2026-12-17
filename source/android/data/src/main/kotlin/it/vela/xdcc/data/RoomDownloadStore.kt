package it.vela.xdcc.data

import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.download.DownloadRequest
import it.vela.xdcc.download.DownloadStore
import it.vela.xdcc.download.TransitionLog

/**
 * [DownloadStore] on Room. The engine writes only on state transitions
 * and periodic checkpoints, never per chunk (CONTRACTS §2).
 */
class RoomDownloadStore(private val dao: DownloadDao, private val keepLog: Int = 2_000) : DownloadStore {
    override suspend fun create(record: DownloadRecord): Long = dao.insert(record.toEntity().copy(id = 0))
    override suspend fun update(record: DownloadRecord) = dao.update(record.toEntity())
    override suspend fun loadAll(): List<DownloadRecord> = dao.all().mapNotNull { it.toRecord() }
    override suspend fun log(entry: TransitionLog) {
        dao.log(DownloadLogEntity(downloadId = entry.downloadId, fromState = entry.from.name, event = entry.event, toState = entry.to?.name, atMs = entry.atMs, note = entry.note))
        if (entry.to?.terminal == true) dao.trimLog(keepLog)
    }
    override suspend fun delete(id: Long) = dao.delete(id)
    suspend fun logFor(id: Long): List<DownloadLogEntity> = dao.logFor(id)
    suspend fun allLog(): List<DownloadLogEntity> = dao.allLog()

    private fun DownloadRecord.toEntity() = DownloadEntity(
        id = id, networkId = request.networkId, serverName = request.serverName, channel = request.channel, bot = request.bot,
        pack = request.pack, listedName = request.listedName, listedSize = request.listedSize, state = state.name,
        fileName = fileName, size = size, offset = offset, queuePosition = queuePosition, errorCode = errorCode,
        errorDetail = errorDetail, attempts = attempts, createdAt = createdAt, updatedAt = updatedAt, resultRef = resultRef,
    )

    private fun DownloadEntity.toRecord(): DownloadRecord? {
        val st = DownloadState.entries.firstOrNull { it.name == state } ?: return null
        return DownloadRecord(
            id, DownloadRequest(networkId, serverName, channel, bot, pack, listedName, listedSize), st, fileName, size,
            offset, queuePosition, errorCode, errorDetail, attempts, createdAt, updatedAt, resultRef,
        )
    }
}
