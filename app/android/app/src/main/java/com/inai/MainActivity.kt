package com.inai

import android.content.pm.ApplicationInfo
import android.os.Bundle
import com.facebook.react.ReactActivity
import com.facebook.react.ReactActivityDelegate
import com.facebook.react.defaults.DefaultNewArchitectureEntryPoint.fabricEnabled
import com.facebook.react.defaults.DefaultReactActivityDelegate
import com.inai.settings.DeviceSettings

class MainActivity : ReactActivity() {

  /**
   * Returns the name of the main component registered from JavaScript. This is used to schedule
   * rendering of the component.
   */
  override fun getMainComponentName(): String = "Inai"

  override fun onCreate(savedInstanceState: Bundle?) {
    // Privacy screen setting: applied before any content is drawn, so the first recents
    // thumbnail after a cold start is already hidden.
    DeviceSettings.applySecureScreen(this, DeviceSettings.isSecureScreen(this))
    // No saved state is passed on (react-native-screens requirement). When Android recreates
    // the activity (a configuration change it does not handle itself, such as the system font
    // size, or a restore after process death), restoring the screen fragments throws
    // "Screen fragments should never be restored" and the app crashes (T10.0, I19). React
    // Native renders the screens again from JS state instead.
    super.onCreate(null)
  }

  /**
   * Returns the instance of the [ReactActivityDelegate]. We use [DefaultReactActivityDelegate]
   * which allows you to enable New Architecture with a single boolean flags [fabricEnabled]
   */
  override fun createReactActivityDelegate(): ReactActivityDelegate =
      object : DefaultReactActivityDelegate(this, mainComponentName, fabricEnabled) {
        /**
         * Debuggable builds only: lets the CI emulator job start the store self-test (an intent
         * extra naming the phase). Release builds never pass launch options.
         */
        override fun getLaunchOptions(): Bundle? {
          val debuggable = (this@MainActivity.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
          val phase = if (debuggable) this@MainActivity.intent?.getStringExtra("inai.selftest") else null
          return phase?.let { Bundle().apply { putString("inaiSelfTest", it) } }
        }
      }
}