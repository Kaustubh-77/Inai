package com.inai.store

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.StrongBoxUnavailableException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * AES-256-GCM key held by the Android Keystore (non-exportable; StrongBox where available,
 * otherwise the TEE). It only wraps the database key. No user authentication is required, so
 * the store opens without a prompt; the device lock still protects the Keystore.
 */
class KeystoreWrappingKey(private val alias: String = ALIAS) : WrappingKey {
  private val keyStore: KeyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

  private fun key(): SecretKey =
    (keyStore.getKey(alias, null) as SecretKey?) ?: generate()

  private fun generate(): SecretKey {
    fun spec(strongBox: Boolean): KeyGenParameterSpec {
      val builder =
        KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
          .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
          .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
          .setKeySize(256)
          .setRandomizedEncryptionRequired(true)
      if (strongBox && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) builder.setIsStrongBoxBacked(true)
      return builder.build()
    }
    val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
      try {
        generator.init(spec(strongBox = true))
        return generator.generateKey()
      } catch (_: StrongBoxUnavailableException) {
        // Fall through to the TEE-backed Keystore; still hardware-protected, never plaintext.
      }
    }
    generator.init(spec(strongBox = false))
    return generator.generateKey()
  }

  override fun encrypt(plain: ByteArray): Pair<ByteArray, ByteArray> {
    val cipher = Cipher.getInstance(TRANSFORMATION)
    cipher.init(Cipher.ENCRYPT_MODE, key())
    return cipher.iv to cipher.doFinal(plain)
  }

  override fun decrypt(iv: ByteArray, cipherText: ByteArray): ByteArray {
    val secret = keyStore.getKey(alias, null) as SecretKey? ?: throw KeyUnavailableException("wrapping key missing")
    val cipher = Cipher.getInstance(TRANSFORMATION)
    cipher.init(Cipher.DECRYPT_MODE, secret, GCMParameterSpec(128, iv))
    return cipher.doFinal(cipherText)
  }

  override fun destroy() {
    if (keyStore.containsAlias(alias)) keyStore.deleteEntry(alias)
  }

  companion object {
    private const val PROVIDER = "AndroidKeyStore"
    private const val ALIAS = "inai_local_store_kek"
    private const val TRANSFORMATION = "AES/GCM/NoPadding"
  }
}
