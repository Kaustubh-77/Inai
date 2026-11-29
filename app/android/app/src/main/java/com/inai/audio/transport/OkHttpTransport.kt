package com.inai.audio.transport

import com.inai.audio.core.Cancellable
import com.inai.audio.core.Scheduler
import com.inai.audio.core.Transport
import com.inai.audio.core.TransportListener
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString

/**
 * TLS WebSocket transport on OkHttp (bundled with React Native). Pure JVM: usable from unit
 * tests against a local backend. The URL never carries credentials; the token is sent in the
 * first message by [com.inai.audio.core.StreamClient]. Nothing here logs payloads.
 */
class OkHttpTransport(private val http: OkHttpClient = sharedClient) : Transport {
  private var socket: WebSocket? = null
  private val reported = AtomicBoolean(false)

  override fun connect(url: String, listener: TransportListener) {
    val request = Request.Builder().url(url).build()
    socket =
      http.newWebSocket(
        request,
        object : WebSocketListener() {
          override fun onOpen(webSocket: WebSocket, response: Response) = listener.onOpen()

          override fun onMessage(webSocket: WebSocket, text: String) = listener.onText(text)

          override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(1000, null)
            if (reported.compareAndSet(false, true)) listener.onClosed(code, reason)
          }

          override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            if (reported.compareAndSet(false, true)) listener.onClosed(code, reason)
          }

          override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            if (reported.compareAndSet(false, true)) listener.onFailure(t.javaClass.simpleName)
          }
        },
      )
  }

  override fun sendText(text: String): Boolean = socket?.send(text) ?: false

  override fun sendBinary(bytes: ByteArray): Boolean = socket?.send(bytes.toByteString()) ?: false

  override fun close(code: Int, reason: String) {
    val ws = socket ?: return
    socket = null
    if (!ws.close(code, reason)) ws.cancel()
  }

  companion object {
    /** Pings detect half-open connections; no read timeout for a long-lived stream. */
    val sharedClient: OkHttpClient by lazy {
      OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .writeTimeout(10, TimeUnit.SECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()
    }
  }
}

/** Single-threaded scheduler backing a [com.inai.audio.core.StreamClient]. */
class ExecutorScheduler(name: String = "inai-transport") : Scheduler {
  private val executor: ScheduledExecutorService =
    Executors.newSingleThreadScheduledExecutor { r -> Thread(r, name).apply { isDaemon = true } }

  override fun post(task: () -> Unit) {
    if (!executor.isShutdown) executor.execute(task)
  }

  override fun schedule(delayMs: Long, task: () -> Unit): Cancellable {
    if (executor.isShutdown) return Cancellable {}
    val future = executor.schedule(task, delayMs, TimeUnit.MILLISECONDS)
    return Cancellable { future.cancel(false) }
  }

  override fun nowMs(): Long = System.currentTimeMillis()

  fun shutdown() {
    executor.shutdown()
  }
}
