package it.vela.xdcc.data

import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.download.DownloadRequest
import it.vela.xdcc.download.TransitionLog
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class RoomDownloadStoreTest {
    private val db = Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext(), VelaDatabase::class.java).allowMainThreadQueries().build()
    private val store = RoomDownloadStore(db.downloads(), keepLog = 3)

    @After
    fun close() = db.close()

    @Test
    fun roundTripKeepsLongOffsetsAndLogRotates() = runBlocking {
        val big = 5L * 1024 * 1024 * 1024 + 7 // beyond 4 GiB: Long required (CONTRACTS §2)
        val rec = DownloadRecord(0, DownloadRequest("1", "Network", null, "Bot", 3, "f.mkv", big), DownloadState.QUEUED_LOCAL, "f.mkv", big, 0, null, null, null, 0, 10, 10)
        val id = store.create(rec)
        store.update(rec.copy(id = id, state = DownloadState.PAUSED_NETWORK, offset = big - 1, attempts = 2, errorCode = "DCC-CLOSED"))
        val back = store.loadAll().single()
        assertEquals(DownloadState.PAUSED_NETWORK, back.state)
        assertEquals(big - 1, back.offset)
        assertEquals(big, back.size)
        assertEquals("DCC-CLOSED", back.errorCode)
        assertEquals(null, back.request.channel)
        repeat(5) { store.log(TransitionLog(id, DownloadState.QUEUED_LOCAL, "E$it", DownloadState.CONNECTING, it.toLong(), null)) }
        store.log(TransitionLog(id, DownloadState.TRANSFERRING, "TRANSFER_COMPLETE", DownloadState.COMPLETED, 9, null))
        assertEquals(3, db.downloads().logFor(id).size)
    }
}
