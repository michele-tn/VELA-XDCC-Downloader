package it.vela.xdcc.data

import android.content.Context
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import java.io.File
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** AES-GCM encryption with a fixed test key: replaces the hardware Keystore, unavailable on the JVM. */
private class TestCipher : SecretCipher {
    private val key = SecretKeySpec(ByteArray(32) { it.toByte() }, "AES")
    override fun encrypt(plain: ByteArray): ByteArray {
        val iv = ByteArray(12) { 7 }
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key, GCMParameterSpec(128, iv)) }
        return iv + c.doFinal(plain)
    }
    override fun decrypt(blob: ByteArray): ByteArray {
        val c = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob.copyOf(12))) }
        return c.doFinal(blob, 12, blob.size - 12)
    }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
// Robolectric's Conscrypt fails the JDK 23 JCE verification for the test AES cipher: the JDK provider is used.
@ConscryptMode(ConscryptMode.Mode.OFF)
class ServerRepositoryTest {
    private val ctx = ApplicationProvider.getApplicationContext<Context>()
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val repo = ServerRepository(db.serverProfiles(), TestCipher(), clock = { 1000L })

    @After
    fun close() = db.close()

    @Test
    fun secretsAreEncryptedAtRestAndRoundTrip() = runBlocking {
        val secrets = ProfileSecrets(serverPassword = "hunter2", saslPassword = "s3cret",
            performCommands = listOf("PRIVMSG NickServ :IDENTIFY hunter2"), channelKeys = mapOf("#p" to "k3y"))
        val id = repo.save(ServerProfile(name = "Network", host = "irc.example.net", saslAccount = "acct", autoJoin = listOf("#p"), secrets = secrets))
        val raw = db.serverProfiles().get(id)!!
        val blobText = String(raw.secretsBlob!!, Charsets.ISO_8859_1)
        listOf("hunter2", "s3cret", "k3y", "IDENTIFY").forEach { assertFalse("in clear text: $it", blobText.contains(it)) }
        val loaded = repo.get(id)
        assertNotNull(loaded)
        assertEquals(secrets, loaded!!.secrets)
        assertEquals(listOf("#p"), loaded.autoJoin)
        // The list does not decrypt secrets.
        assertEquals(ProfileSecrets(), repo.observeProfiles().first().single().secrets)
    }

    @Test
    fun noProfilesPreloaded() = runBlocking {
        assertTrue(repo.observeProfiles().first().isEmpty())
    }

    @Test(expected = IllegalArgumentException::class)
    fun invalidProfileIsRejected(): Unit = runBlocking {
        repo.save(ServerProfile(name = "", host = "bad host"))
    }

    @Test
    fun settingsHaveSafeDefaultsAndReset() = runBlocking {
        val file = File(ctx.cacheDir, "settings_test.preferences_pb").apply { delete() }
        val settings = SettingsRepository(PreferenceDataStoreFactory.create(produceFile = { file }))
        val d = settings.settings.first()
        assertFalse(d.allowLocalDccHosts)
        assertTrue(d.invisibleMode)
        assertTrue(d.detailedExplanations)
        assertEquals(SearchMode.LOCAL_SOURCES, d.searchMode)
        assertFalse(d.dynamicColor)
        val nick = settings.ensureGlobalNick()
        assertEquals(nick, settings.ensureGlobalNick()) // stable after generation
        settings.update { it.copy(allowLocalDccHosts = true, language = AppLanguage.GERMAN, detailedExplanations = false) }
        settings.resetToSafeDefaults()
        val r = settings.settings.first()
        assertFalse(r.allowLocalDccHosts)
        assertTrue(r.detailedExplanations)
        assertEquals(AppLanguage.GERMAN, r.language)
        assertEquals(nick, r.globalNick)
    }
}
