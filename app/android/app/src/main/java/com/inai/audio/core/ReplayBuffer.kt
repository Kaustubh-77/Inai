package com.inai.audio.core

/**
 * Bounded in-memory replay window of unacknowledged chunks (A8). Never written to disk.
 *
 * When the byte budget is exceeded the oldest chunks are evicted and reported as lost, so the
 * caller can record a capture gap for audio that can no longer be replayed. The budget is set by
 * measurement (T4.1); callers pass it in.
 */
class ReplayBuffer(private val maxBytes: Int) {
  init {
    require(maxBytes > 0)
  }

  data class Lost(val fromOffsetMs: Long, val toOffsetMs: Long, val lastSeq: Long)

  private val chunks = ArrayDeque<AudioChunk>()
  var bytes: Int = 0
    private set

  val size: Int
    get() = chunks.size

  /** Adds a chunk; returns the interval evicted to stay within budget, if any. */
  fun add(chunk: AudioChunk): Lost? {
    chunks.addLast(chunk)
    bytes += chunk.pcm.size
    var lost: Lost? = null
    while (bytes > maxBytes && chunks.size > 1) {
      val evicted = chunks.removeFirst()
      bytes -= evicted.pcm.size
      val end = evicted.captureOffsetMs + evicted.durationMs
      lost =
        if (lost == null) Lost(evicted.captureOffsetMs, end, evicted.seq)
        else lost.copy(toOffsetMs = end, lastSeq = evicted.seq)
    }
    return lost
  }

  /** Server accepted everything up to and including [seq]. */
  fun acknowledge(seq: Long) {
    while (chunks.isNotEmpty() && chunks.first().seq <= seq) {
      bytes -= chunks.removeFirst().pcm.size
    }
  }

  /** Chunks after [lastAccepted], in order, for replay after a reconnect. */
  fun unacknowledgedAfter(lastAccepted: Long): List<AudioChunk> =
    chunks.filter { it.seq > lastAccepted }

  /** Reassigns contiguous sequence numbers starting at [first]; returns the next free number. */
  fun renumberFrom(first: Long): Long {
    var next = first
    val renumbered = chunks.map { AudioChunk(next++, it.captureOffsetMs, it.durationMs, it.vadSpeech, it.pcm) }
    chunks.clear()
    chunks.addAll(renumbered)
    return next
  }

  fun lastSeq(): Long? = chunks.lastOrNull()?.seq

  fun find(seq: Long): AudioChunk? {
    val first = chunks.firstOrNull()?.seq ?: return null
    val index = seq - first
    if (index < 0 || index >= chunks.size) return null
    return chunks[index.toInt()].takeIf { it.seq == seq }
  }

  fun oldestSeq(): Long? = chunks.firstOrNull()?.seq

  fun clear() {
    chunks.clear()
    bytes = 0
  }
}
