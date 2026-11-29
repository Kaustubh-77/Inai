package com.inai.audio

import android.util.Base64
import com.inai.audio.core.Json
import com.inai.audio.core.TokenProvider
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Firebase ID tokens for the native stream, obtained from the JS Firebase session.
 *
 * Unlike the one-off hand-off at start, the engine asks JS for a fresh token whenever it needs one
 * (before expiry for in-band re-auth, and on every reconnect after expiry). JS answers with
 * `updateAuthToken`. When JS is suspended and the cached token has expired, no token is returned:
 * the stream client keeps buffering in memory and records `auth_expired` gaps for audio that
 * leaves the replay window, instead of sending an invalid token.
 *
 * The native Firebase SDK provider (works without JS) replaces this once a Firebase project exists
 * (open decision); it implements the same [TokenProvider] interface.
 *
 * Tokens are held in memory only and never logged.
 */
class BridgeTokenProvider(
  /** Emits a token request to JS; returns false if no JS listener is attached. */
  private val requestFromJs: () -> Boolean,
  private val nowMs: () -> Long = System::currentTimeMillis,
) : TokenProvider {
  private val lock = Any()
  private var token: String? = null
  private var expiresAtMs: Long = 0
  private val waiters = mutableListOf<(String?) -> Unit>()
  private val timer = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "inai-token").apply { isDaemon = true } }

  /** A token pushed by JS (at start or in answer to a request). */
  fun offer(newToken: String) {
    val callbacks: List<(String?) -> Unit>
    synchronized(lock) {
      token = newToken
      expiresAtMs = expiryOf(newToken) ?: (nowMs() + ASSUMED_LIFETIME_MS)
      callbacks = waiters.toList()
      waiters.clear()
    }
    callbacks.forEach { it(newToken) }
  }

  fun clear() {
    synchronized(lock) {
      token = null
      expiresAtMs = 0
    }
  }

  private fun validCached(minRemainingMs: Long): String? =
    synchronized(lock) { token?.takeIf { expiresAtMs - nowMs() > minRemainingMs } }

  override fun requestToken(forceRefresh: Boolean, callback: (String?) -> Unit) {
    if (!forceRefresh) {
      validCached(FRESH_ENOUGH_MS)?.let {
        callback(it)
        return
      }
    }
    synchronized(lock) { waiters.add(callback) }
    if (!requestFromJs()) {
      // JS is not attached (suspended or not running): answer with what is still valid.
      answerWaiter(callback, validCached(0))
      return
    }
    timer.schedule(
      { answerWaiter(callback, validCached(0)) }, // no answer in time: still-valid token or null
      REQUEST_TIMEOUT_MS,
      TimeUnit.MILLISECONDS,
    )
  }

  private fun answerWaiter(callback: (String?) -> Unit, value: String?) {
    val pending = synchronized(lock) { waiters.remove(callback) }
    if (pending) callback(value)
  }

  companion object {
    private const val FRESH_ENOUGH_MS = 120_000L
    private const val REQUEST_TIMEOUT_MS = 10_000L
    /** Firebase ID tokens last one hour; used only if the token's own expiry is unreadable. */
    private const val ASSUMED_LIFETIME_MS = 55 * 60_000L

    /** Reads `exp` from the JWT payload for scheduling only (the server verifies the token). */
    fun expiryOf(jwt: String): Long? {
      val parts = jwt.split('.')
      if (parts.size != 3) return null
      return try {
        val payload = String(Base64.decode(parts[1], Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING))
        @Suppress("UNCHECKED_CAST")
        val claims = Json.parse(payload) as? Map<String, Any?> ?: return null
        when (val exp = claims["exp"]) {
          is Long -> exp * 1000
          is Double -> (exp * 1000).toLong()
          else -> null
        }
      } catch (_: Exception) {
        null
      }
    }
  }
}
