package com.inai.store

import java.io.File
import java.io.IOException
import java.security.SecureRandom

/** Encrypts small secrets with a key that never leaves secure hardware (Android Keystore). */
interface WrappingKey {
  /** Returns (iv, ciphertext including the authentication tag). */
  fun encrypt(plain: ByteArray): Pair<ByteArray, ByteArray>

  fun decrypt(iv: ByteArray, cipherText: ByteArray): ByteArray

  /** Removes the wrapping key itself (account deletion / sign-out wipe). */
  fun destroy()
}

/** The stored database key cannot be unwrapped (for example the Keystore key was lost). */
class KeyUnavailableException(message: String, cause: Throwable? = null) : IOException(message, cause)

/**
 * The local store's SQLCipher key (A2): 32 random bytes, stored only wrapped by a non-exportable
 * Keystore AES-GCM key, in an app-private, no-backup file. The plaintext key exists only in
 * memory while the database is being opened.
 *
 * File format: version (1 byte) | iv length (1 byte) | iv | ciphertext. Written atomically.
 */
class DatabaseKeyManager(
  private val file: File,
  private val wrapping: () -> WrappingKey,
  private val random: SecureRandom = SecureRandom(),
) {
  /** Returns the existing key, or creates one if none exists. Never silently replaces a key. */
  @Synchronized
  fun getOrCreate(): ByteArray {
    if (file.exists()) return read()
    val key = ByteArray(KEY_BYTES).also { random.nextBytes(it) }
    val (iv, cipherText) = wrapping().encrypt(key)
    require(iv.size in 1..255)
    val tmp = File(file.parentFile, file.name + ".tmp")
    tmp.outputStream().use { out ->
      out.write(VERSION)
      out.write(iv.size)
      out.write(iv)
      out.write(cipherText)
      out.fd.sync()
    }
    if (!tmp.renameTo(file)) {
      tmp.delete()
      throw IOException("could not store the database key")
    }
    return key
  }

  @Synchronized
  fun exists(): Boolean = file.exists()

  /** Deletes the wrapped key and the wrapping key. The database becomes unreadable. */
  @Synchronized
  fun delete() {
    file.delete()
    File(file.parentFile, file.name + ".tmp").delete()
    wrapping().destroy()
  }

  private fun read(): ByteArray {
    val bytes = file.readBytes()
    if (bytes.size < 3 || bytes[0].toInt() != VERSION) throw KeyUnavailableException("unknown key format")
    val ivLength = bytes[1].toInt() and 0xff
    if (ivLength == 0 || bytes.size <= 2 + ivLength) throw KeyUnavailableException("truncated key file")
    val iv = bytes.copyOfRange(2, 2 + ivLength)
    val cipherText = bytes.copyOfRange(2 + ivLength, bytes.size)
    val key =
      try {
        wrapping().decrypt(iv, cipherText)
      } catch (e: Exception) {
        throw KeyUnavailableException("database key cannot be unwrapped", e)
      }
    if (key.size != KEY_BYTES) throw KeyUnavailableException("unexpected key length")
    return key
  }

  companion object {
    const val KEY_BYTES = 32
    private const val VERSION = 1

    /** SQLCipher raw-key form (`x'<64 hex>'`): the random key is used directly, without a KDF. */
    fun rawKeyLiteral(key: ByteArray): String {
      require(key.size == KEY_BYTES)
      val hex = StringBuilder(2 * key.size + 3).append("x'")
      for (b in key) {
        val v = b.toInt() and 0xff
        hex.append(HEX[v ushr 4]).append(HEX[v and 0x0f])
      }
      return hex.append('\'').toString()
    }

    private val HEX = "0123456789ABCDEF".toCharArray()

    /** True if [file] starts with the plaintext SQLite header (an unencrypted database). */
    fun isPlaintextSqlite(file: File): Boolean {
      if (!file.exists() || file.length() < 16) return false
      val header = ByteArray(16)
      file.inputStream().use { input -> if (input.read(header) != 16) return false }
      return header.contentEquals("SQLite format 3\u0000".toByteArray(Charsets.US_ASCII))
    }
  }
}
