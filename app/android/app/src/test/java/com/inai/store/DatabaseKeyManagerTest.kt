package com.inai.store

import java.io.File
import java.nio.file.Files
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** Software AES-GCM stand-in for the Keystore key (the Keystore itself needs a device). */
private class SoftwareWrappingKey : WrappingKey {
  var key: SecretKey? = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
  var destroyed = false

  override fun encrypt(plain: ByteArray): Pair<ByteArray, ByteArray> {
    val c = Cipher.getInstance("AES/GCM/NoPadding")
    c.init(Cipher.ENCRYPT_MODE, key)
    return c.iv to c.doFinal(plain)
  }

  override fun decrypt(iv: ByteArray, cipherText: ByteArray): ByteArray {
    val c = Cipher.getInstance("AES/GCM/NoPadding")
    c.init(Cipher.DECRYPT_MODE, key ?: throw KeyUnavailableException("gone"), GCMParameterSpec(128, iv))
    return c.doFinal(cipherText)
  }

  override fun destroy() {
    destroyed = true
    key = null
  }
}

class DatabaseKeyManagerTest {
  private val dir: File = Files.createTempDirectory("inai-key").toFile()
  private val file = File(dir, "store.key")
  private val wrapping = SoftwareWrappingKey()
  private val manager = DatabaseKeyManager(file, { wrapping })

  @Test
  fun `creates a random 256-bit key once and returns the same key afterwards`() {
    val first = manager.getOrCreate()
    assertEquals(32, first.size)
    assertArrayEquals(first, manager.getOrCreate())
    assertArrayEquals(first, DatabaseKeyManager(file, { wrapping }).getOrCreate())
  }

  @Test
  fun `the key is never stored in plaintext`() {
    val key = manager.getOrCreate()
    val stored = file.readBytes()
    val hex = DatabaseKeyManager.rawKeyLiteral(key)
    assertFalse(stored.toList().windowed(key.size).any { it == key.toList() })
    assertFalse(String(stored, Charsets.ISO_8859_1).contains(hex.substring(2, 66)))
  }

  @Test
  fun `an unreadable key fails loudly and is never replaced silently`() {
    manager.getOrCreate()
    val before = file.readBytes()
    wrapping.key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    try {
      manager.getOrCreate()
      fail("expected KeyUnavailableException")
    } catch (_: KeyUnavailableException) {}
    assertArrayEquals("key file untouched", before, file.readBytes())
  }

  @Test
  fun `a corrupted key file is reported as unavailable`() {
    manager.getOrCreate()
    file.writeBytes(byteArrayOf(1, 12, 0))
    try {
      manager.getOrCreate()
      fail("expected KeyUnavailableException")
    } catch (_: KeyUnavailableException) {}
  }

  @Test
  fun `delete removes the wrapped key and the wrapping key`() {
    val first = manager.getOrCreate()
    manager.delete()
    assertFalse(file.exists())
    assertTrue(wrapping.destroyed)
    wrapping.key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
    assertNotEquals(first.toList(), manager.getOrCreate().toList())
  }

  @Test
  fun `raw key literal is the SQLCipher x-quote hex form`() {
    val literal = DatabaseKeyManager.rawKeyLiteral(ByteArray(32) { it.toByte() })
    assertEquals(67, literal.length)
    assertTrue(literal.startsWith("x'000102") && literal.endsWith("1F'"))
  }

  @Test
  fun `detects a plaintext sqlite header`() {
    val db = File(dir, "plain.db")
    db.writeBytes("SQLite format 3\u0000".toByteArray(Charsets.US_ASCII) + ByteArray(100))
    assertTrue(DatabaseKeyManager.isPlaintextSqlite(db))
    db.writeBytes(ByteArray(116) { 0x5a })
    assertFalse(DatabaseKeyManager.isPlaintextSqlite(db))
    assertFalse(DatabaseKeyManager.isPlaintextSqlite(File(dir, "missing.db")))
  }
}
