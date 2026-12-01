package com.inai.settings

import android.app.Activity
import android.content.Context
import android.content.SharedPreferences
import android.view.WindowManager
import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.UiThreadUtil
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider
import com.inai.audio.NativeInaiDeviceSettingsSpec

/**
 * Device-local, non-sensitive settings. Stored in an app-private SharedPreferences file, which
 * the backup rules exclude (data_extraction_rules.xml, allowBackup=false). Transcripts, tokens
 * and keys must never be stored here.
 */
object DeviceSettings {
  private const val FILE = "inai_device_settings"
  private const val SECURE_SCREEN = "native.secure_screen"
  /** JS keys are namespaced so they can never overwrite native keys. */
  const val JS_PREFIX = "js."
  const val MAX_KEY_LENGTH = 64
  const val MAX_VALUE_LENGTH = 8 * 1024

  fun prefs(context: Context): SharedPreferences =
    context.applicationContext.getSharedPreferences(FILE, Context.MODE_PRIVATE)

  fun isSecureScreen(context: Context): Boolean = prefs(context).getBoolean(SECURE_SCREEN, false)

  fun setSecureScreen(context: Context, enabled: Boolean) {
    prefs(context).edit().putBoolean(SECURE_SCREEN, enabled).apply()
  }

  /** Applies or clears FLAG_SECURE (no recents thumbnail content, no screenshots). */
  fun applySecureScreen(activity: Activity, enabled: Boolean) {
    if (enabled) {
      activity.window.setFlags(
        WindowManager.LayoutParams.FLAG_SECURE,
        WindowManager.LayoutParams.FLAG_SECURE,
      )
    } else {
      activity.window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }
  }

  fun validKey(key: String): Boolean =
    key.isNotEmpty() &&
      key.length <= MAX_KEY_LENGTH &&
      key.all { it.isLetterOrDigit() || it == '.' || it == '_' || it == '-' }
}

class InaiDeviceSettingsModule(private val reactContext: ReactApplicationContext) :
  NativeInaiDeviceSettingsSpec(reactContext) {

  private val prefs = DeviceSettings.prefs(reactContext)

  override fun getValue(key: String, promise: Promise) {
    if (!DeviceSettings.validKey(key)) {
      promise.reject("invalid_key", "invalid key")
      return
    }
    promise.resolve(prefs.getString(DeviceSettings.JS_PREFIX + key, null))
  }

  override fun setValue(key: String, value: String, promise: Promise) {
    if (!DeviceSettings.validKey(key) || value.length > DeviceSettings.MAX_VALUE_LENGTH) {
      promise.reject("invalid_value", "invalid key or value")
      return
    }
    prefs.edit().putString(DeviceSettings.JS_PREFIX + key, value).apply()
    promise.resolve(null)
  }

  override fun removeValue(key: String, promise: Promise) {
    if (!DeviceSettings.validKey(key)) {
      promise.reject("invalid_key", "invalid key")
      return
    }
    prefs.edit().remove(DeviceSettings.JS_PREFIX + key).apply()
    promise.resolve(null)
  }

  override fun setSecureScreen(enabled: Boolean, promise: Promise) {
    DeviceSettings.setSecureScreen(reactContext, enabled)
    val activity = reactContext.currentActivity
    if (activity == null) {
      // Applied by MainActivity.onCreate on the next start.
      promise.resolve(null)
      return
    }
    UiThreadUtil.runOnUiThread {
      DeviceSettings.applySecureScreen(activity, enabled)
      promise.resolve(null)
    }
  }
}

class InaiDeviceSettingsPackage : BaseReactPackage() {
  override fun getModule(name: String, reactContext: ReactApplicationContext): NativeModule? =
    if (name == NativeInaiDeviceSettingsSpec.NAME) InaiDeviceSettingsModule(reactContext) else null

  override fun getReactModuleInfoProvider(): ReactModuleInfoProvider = ReactModuleInfoProvider {
    mapOf(
      NativeInaiDeviceSettingsSpec.NAME to
        ReactModuleInfo(
          name = NativeInaiDeviceSettingsSpec.NAME,
          className = NativeInaiDeviceSettingsSpec.NAME,
          canOverrideExistingModule = false,
          needsEagerInit = false,
          isCxxModule = false,
          isTurboModule = true,
        )
    )
  }
}
