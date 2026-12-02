package com.inai

import android.content.pm.ApplicationInfo
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import androidx.core.view.children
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
    restoreAppThemeBackgroundAfterFirstContent()
  }

  /**
   * The activity starts with LaunchTheme (manifest), whose window background is white with the
   * Inai mark. It stays visible until React Native shows a view with its own background that
   * fills the window (its first real screen), so start-up never shows an empty or dark window.
   * AppTheme's window background is then restored, so the app looks as before, for example
   * behind the keyboard. A fallback restores it anyway after [RESTORE_FALLBACK_MS].
   */
  private fun restoreAppThemeBackgroundAfterFirstContent() {
    val content = findViewById<ViewGroup>(android.R.id.content) ?: return
    var restored = false
    fun restore() {
      if (restored) return
      restored = true
      val attrs = obtainStyledAttributes(R.style.AppTheme, intArrayOf(android.R.attr.windowBackground))
      try {
        attrs.getDrawable(0)?.let { window.setBackgroundDrawable(it) }
      } finally {
        attrs.recycle()
      }
    }
    val listener =
        object : ViewTreeObserver.OnPreDrawListener {
          override fun onPreDraw(): Boolean {
            if (restored || coversWindow(content, content.width, content.height, 0)) {
              content.viewTreeObserver.removeOnPreDrawListener(this)
              restore()
            }
            return true
          }
        }
    content.viewTreeObserver.addOnPreDrawListener(listener)
    content.postDelayed({ restore() }, RESTORE_FALLBACK_MS)
  }

  /** True once a descendant with its own background fills (nearly) the whole content area. */
  private fun coversWindow(view: View, w: Int, h: Int, depth: Int): Boolean {
    if (depth > 0 && view.background != null && view.isShown && w > 0 &&
        view.width >= w && view.height * 10 >= h * 9) {
      return true
    }
    if (view !is ViewGroup || depth >= MAX_COVER_DEPTH) return false
    for (child in view.children) if (coversWindow(child, w, h, depth + 1)) return true
    return false
  }

  private companion object {
    const val RESTORE_FALLBACK_MS = 15_000L
    const val MAX_COVER_DEPTH = 8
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