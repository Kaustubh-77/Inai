package com.inai.audio

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities

/** Tells the stream client when a validated network becomes available, to retry at once. */
class NetworkMonitor(context: Context, private val onAvailable: () -> Unit) {
  private val manager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
  private var callback: ConnectivityManager.NetworkCallback? = null

  fun start() {
    if (callback != null) return
    val cb =
      object : ConnectivityManager.NetworkCallback() {
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
          if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)) onAvailable()
        }
      }
    try {
      manager.registerDefaultNetworkCallback(cb)
      callback = cb
    } catch (_: RuntimeException) {
      // Too many callbacks or permission missing: backoff retries still work.
    }
  }

  fun stop() {
    callback?.let {
      try {
        manager.unregisterNetworkCallback(it)
      } catch (_: IllegalArgumentException) {
      }
    }
    callback = null
  }
}
