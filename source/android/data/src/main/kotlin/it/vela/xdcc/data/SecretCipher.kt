package it.vela.xdcc.data

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.nio.ByteBuffer
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Encryption of secrets at rest. Separate interface so it can be tested without hardware Keystore. */
interface SecretCipher {
    fun encrypt(plain: ByteArray): ByteArray
    fun decrypt(blob: ByteArray): ByteArray
}

/**
 * AES-256-GCM with a non-exportable key generated in the Android Keystore
 * (documented APIs: KeyGenParameterSpec, provider "AndroidKeyStore").
 * Replaces EncryptedSharedPreferences (androidx.security:security-crypto
 * deprecated). Blob format: [1 byte version][12 byte IV][ciphertext+tag].
 */
class KeystoreSecretCipher(private val alias: String = "vela_secrets_v1") : SecretCipher {

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(PROVIDER).apply { load(null) }
        (ks.getKey(alias, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
        gen.init(
            KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    override fun encrypt(plain: ByteArray): ByteArray {
        val c = Cipher.getInstance(TRANSFORMATION)
        c.init(Cipher.ENCRYPT_MODE, key())
        val iv = c.iv
        val ct = c.doFinal(plain)
        return ByteBuffer.allocate(1 + iv.size + ct.size).put(VERSION).put(iv).put(ct).array()
    }

    override fun decrypt(blob: ByteArray): ByteArray {
        require(blob.size > 1 + IV_LEN && blob[0] == VERSION) { "unrecognized secrets format" }
        val iv = blob.copyOfRange(1, 1 + IV_LEN)
        val c = Cipher.getInstance(TRANSFORMATION)
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, iv))
        return c.doFinal(blob, 1 + IV_LEN, blob.size - 1 - IV_LEN)
    }

    companion object {
        private const val PROVIDER = "AndroidKeyStore"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val VERSION: Byte = 1
        private const val IV_LEN = 12
    }
}
