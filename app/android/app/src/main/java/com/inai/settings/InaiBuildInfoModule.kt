package com.inai.settings

import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider
import com.inai.BuildConfig
import com.inai.audio.NativeInaiBuildInfoSpec

/**
 * Build-time environment and endpoints (not secrets). Release builds set them through
 * inaiEnvironment, inaiApiBaseUrl and inaiStreamUrl, validated by Gradle before the build runs.
 * Debug builds report "dev" with empty endpoints.
 */
class InaiBuildInfoModule(reactContext: ReactApplicationContext) :
  NativeInaiBuildInfoSpec(reactContext) {

  override fun getTypedExportedConstants(): MutableMap<String, Any> =
    mutableMapOf(
      "environment" to BuildConfig.INAI_ENVIRONMENT,
      "apiBaseUrl" to BuildConfig.INAI_API_BASE_URL,
      "streamUrl" to BuildConfig.INAI_STREAM_URL,
    )
}

class InaiBuildInfoPackage : BaseReactPackage() {
  override fun getModule(name: String, reactContext: ReactApplicationContext): NativeModule? =
    if (name == NativeInaiBuildInfoSpec.NAME) InaiBuildInfoModule(reactContext) else null

  override fun getReactModuleInfoProvider(): ReactModuleInfoProvider = ReactModuleInfoProvider {
    mapOf(
      NativeInaiBuildInfoSpec.NAME to
        ReactModuleInfo(
          name = NativeInaiBuildInfoSpec.NAME,
          className = NativeInaiBuildInfoSpec.NAME,
          canOverrideExistingModule = false,
          needsEagerInit = false,
          isCxxModule = false,
          isTurboModule = true,
        )
    )
  }
}
