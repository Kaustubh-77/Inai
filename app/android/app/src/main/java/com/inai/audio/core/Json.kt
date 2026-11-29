package com.inai.audio.core

/**
 * Minimal JSON codec for the stream protocol (objects, arrays, strings, numbers, booleans,
 * null). Kept dependency-free so the transport core runs unchanged in JVM unit tests and stays a
 * straightforward reference for the iOS port.
 */
object Json {
  fun encode(value: Any?): String = StringBuilder().also { write(it, value) }.toString()

  private fun write(out: StringBuilder, value: Any?) {
    when (value) {
      null -> out.append("null")
      is String -> writeString(out, value)
      is Boolean -> out.append(if (value) "true" else "false")
      is Int, is Long, is Short, is Byte -> out.append(value.toString())
      is Double -> {
        require(value.isFinite()) { "non-finite number" }
        if (value == Math.floor(value) && kotlin.math.abs(value) < 1e15) {
          out.append(value.toLong().toString())
        } else {
          out.append(value.toString())
        }
      }
      is Float -> write(out, value.toDouble())
      is Map<*, *> -> {
        out.append('{')
        var first = true
        for ((k, v) in value) {
          if (!first) out.append(',')
          first = false
          writeString(out, k.toString())
          out.append(':')
          write(out, v)
        }
        out.append('}')
      }
      is Iterable<*> -> {
        out.append('[')
        var first = true
        for (v in value) {
          if (!first) out.append(',')
          first = false
          write(out, v)
        }
        out.append(']')
      }
      else -> throw IllegalArgumentException("unsupported JSON value ${value.javaClass.simpleName}")
    }
  }

  private fun writeString(out: StringBuilder, s: String) {
    out.append('"')
    for (c in s) {
      when (c) {
        '"' -> out.append("\\\"")
        '\\' -> out.append("\\\\")
        '\n' -> out.append("\\n")
        '\r' -> out.append("\\r")
        '\t' -> out.append("\\t")
        '\b' -> out.append("\\b")
        '\u000C' -> out.append("\\f")
        else ->
          if (c < ' ' || c == '\u2028' || c == '\u2029') {
            out.append(String.format("\\u%04x", c.code))
          } else {
            out.append(c)
          }
      }
    }
    out.append('"')
  }

  class ParseException(message: String) : Exception(message)

  /** Parses a JSON document. Numbers become Long when integral, otherwise Double. */
  fun parse(text: String): Any? {
    val p = Parser(text)
    val value = p.value(0)
    p.skipWs()
    if (!p.atEnd()) throw ParseException("trailing data")
    return value
  }

  private class Parser(private val s: String) {
    private var i = 0

    fun atEnd() = i >= s.length

    fun skipWs() {
      while (i < s.length && s[i].isWhitespace()) i++
    }

    fun value(depth: Int): Any? {
      if (depth > 32) throw ParseException("too deep")
      skipWs()
      if (atEnd()) throw ParseException("unexpected end")
      return when (val c = s[i]) {
        '{' -> obj(depth)
        '[' -> arr(depth)
        '"' -> str()
        't' -> literal("true", true)
        'f' -> literal("false", false)
        'n' -> literal("null", null)
        else -> if (c == '-' || c.isDigit()) num() else throw ParseException("unexpected '$c'")
      }
    }

    private fun literal(word: String, result: Any?): Any? {
      if (!s.startsWith(word, i)) throw ParseException("bad literal")
      i += word.length
      return result
    }

    private fun obj(depth: Int): Map<String, Any?> {
      i++
      val map = LinkedHashMap<String, Any?>()
      skipWs()
      if (i < s.length && s[i] == '}') {
        i++
        return map
      }
      while (true) {
        skipWs()
        if (atEnd() || s[i] != '"') throw ParseException("expected key")
        val key = str()
        skipWs()
        if (atEnd() || s[i] != ':') throw ParseException("expected ':'")
        i++
        map[key] = value(depth + 1)
        skipWs()
        if (atEnd()) throw ParseException("unterminated object")
        when (s[i++]) {
          ',' -> continue
          '}' -> return map
          else -> throw ParseException("expected ',' or '}'")
        }
      }
    }

    private fun arr(depth: Int): List<Any?> {
      i++
      val list = ArrayList<Any?>()
      skipWs()
      if (i < s.length && s[i] == ']') {
        i++
        return list
      }
      while (true) {
        list.add(value(depth + 1))
        skipWs()
        if (atEnd()) throw ParseException("unterminated array")
        when (s[i++]) {
          ',' -> continue
          ']' -> return list
          else -> throw ParseException("expected ',' or ']'")
        }
      }
    }

    private fun str(): String {
      i++ // opening quote
      val out = StringBuilder()
      while (true) {
        if (atEnd()) throw ParseException("unterminated string")
        val c = s[i++]
        when {
          c == '"' -> return out.toString()
          c == '\\' -> {
            if (atEnd()) throw ParseException("bad escape")
            when (val e = s[i++]) {
              '"' -> out.append('"')
              '\\' -> out.append('\\')
              '/' -> out.append('/')
              'b' -> out.append('\b')
              'f' -> out.append('\u000C')
              'n' -> out.append('\n')
              'r' -> out.append('\r')
              't' -> out.append('\t')
              'u' -> {
                if (i + 4 > s.length) throw ParseException("bad unicode escape")
                out.append(s.substring(i, i + 4).toInt(16).toChar())
                i += 4
              }
              else -> throw ParseException("bad escape '$e'")
            }
          }
          else -> out.append(c)
        }
      }
    }

    private fun num(): Number {
      val start = i
      if (s[i] == '-') i++
      while (i < s.length && (s[i].isDigit() || s[i] in ".eE+-")) i++
      val token = s.substring(start, i)
      return token.toLongOrNull() ?: token.toDoubleOrNull() ?: throw ParseException("bad number")
    }
  }
}

internal fun Map<String, Any?>.str(key: String): String? = this[key] as? String

internal fun Map<String, Any?>.long(key: String): Long? =
  when (val v = this[key]) {
    is Long -> v
    is Double -> v.toLong()
    else -> null
  }
