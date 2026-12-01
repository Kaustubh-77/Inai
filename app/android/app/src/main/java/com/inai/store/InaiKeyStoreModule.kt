package com.inai.store

import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider
import com.inai.audio.NativeInaiKeyStoreSpec
import java.io.File
import java.util.concurrent.Executors

/**
 * Local-store key bridge (A2). The key file lives in `noBackupFilesDir`, so it is never part of
 * a device or cloud backup; the app also disables backups for the database (A12).
 */
class InaiKeyStoreModule(private val reactContext: ReactApplicationContext) :
  NativeInaiKeyStoreSpec(reactContext) {

  private val keys =
    DatabaseKeyManager(File(reactContext.noBackupFilesDir, KEY_FILE), { KeystoreWrappingKey() })

  override fun getDatabaseKey(promise: Promise) =
    io.execute {
      try {
        val key = keys.getOrCreate()
        try {
          promise.resolve(DatabaseKeyManager.rawKeyLiteral(key))
        } finally {
          key.fill(0)
        }
      } catch (e: KeyUnavailableException) {
        promise.reject("key_unavailable", "the local store key cannot be read")
      } catch (e: Exception) {
        promise.reject("key_error", "the local store key could not be created")
      }
    }

  override fun hasDatabaseKey(promise: Promise) = io.execute { promise.resolve(keys.exists()) }

  override fun deleteDatabaseKey(promise: Promise) =
    io.execute {
      try {
        keys.delete()
        promise.resolve(null)
      } catch (e: Exception) {
        promise.reject("key_error", "the local store key could not be deleted")
      }
    }

  override fun isPlaintextDatabase(name: String, promise: Promise) =
    io.execute {
      if (!validName(name)) {
        promise.reject("invalid_name", "invalid database name")
        return@execute
      }
      promise.resolve(DatabaseKeyManager.isPlaintextSqlite(reactContext.getDatabasePath(name)))
    }

  override fun deleteDatabaseFile(name: String, promise: Promise) =
    io.execute {
      if (!validName(name)) {
        promise.reject("invalid_name", "invalid database name")
        return@execute
      }
      // Removes the database with its -journal, -wal and -shm files. Its return value is false
      // both on failure and when there was nothing to delete, so check the outcome instead: a
      // database file that is still there is a failed wipe and must be reported.
      reactContext.deleteDatabase(name)
      if (reactContext.getDatabasePath(name).exists()) {
        promise.reject("delete_failed", "the local store file could not be deleted")
      } else {
        promise.resolve(null)
      }
    }

  private fun validName(name: String) =
    name.isNotEmpty() && !name.contains('/') && !name.contains('\\') && !name.startsWith(".")

  companion object {
    private const val KEY_FILE = "inai_local_store.key"
    private val io = Executors.newSingleThreadExecutor { r -> Thread(r, "inai-keystore") }
  }
}

class InaiKeyStorePackage : BaseReactPackage() {
  override fun getModule(name: String, reactContext: ReactApplicationContext): NativeModule? =
    if (name == NativeInaiKeyStoreSpec.NAME) InaiKeyStoreModule(reactContext) else null

  override fun getReactModuleInfoProvider(): ReactModuleInfoProvider = ReactModuleInfoProvider {
    mapOf(
      NativeInaiKeyStoreSpec.NAME to
        ReactModuleInfo(
          name = NativeInaiKeyStoreSpec.NAME,
          className = NativeInaiKeyStoreSpec.NAME,
          canOverrideExistingModule = false,
          needsEagerInit = false,
          isCxxModule = false,
          isTurboModule = true,
        )
    )
  }
}
