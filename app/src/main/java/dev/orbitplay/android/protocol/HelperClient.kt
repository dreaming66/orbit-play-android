package dev.orbitplay.android.protocol

import dev.orbitplay.android.i18n.OrbitI18n.tr
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.OutputStream
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.StandardCharsets

class FlowException(
    val code: String,
    override val message: String,
    val refused: Boolean = false,
    var nativeCode: Int? = null
) : Exception(message)

object HelperProtocol {
    const val PORT = 34179
    val LINK_FIELDS = mapOf(
        "server" to Pair("X-Orbit-Play-Link-Server", 159),
        "network" to Pair("X-Orbit-Play-Link-Network", 47),
        "code" to Pair("X-Orbit-Play-Link-Code", 31)
    )

    fun lanAddress(value: String?): String {
        val text = value?.trim().orEmpty()
        val parts = text.split('.')
        if (parts.size != 4 || parts.any { p ->
                p.isEmpty() || p.length > 3 || !p.all { it.isDigit() } || (p.length > 1 && p.startsWith('0')) || (p.toIntOrNull() !in 0..255)
            }
        ) {
            throw FlowException("address", tr("Enter your PS5’s local IPv4 address, as shown in its network settings."))
        }
        val a = parts[0].toInt()
        val b = parts[1].toInt()
        val isPrivate = a == 10 || (a == 172 && b in 16..31) || (a == 192 && b == 168)
        if (!isPrivate) {
            throw FlowException("address", tr("Use a private local address. Orbit Play does not connect over the internet."))
        }
        return text
    }

    fun isPrivateAddress(value: String?): Boolean = try {
        lanAddress(value)
        true
    } catch (_: FlowException) {
        false
    }
}

class HelperClient(
    host: String,
    var token: String = "",
    var via: Pair<String, Int>? = null,
    var timeoutMs: Int = 6000
) {
    var host: String = HelperProtocol.lanAddress(host)
    private val connLock = Any()
    private var pooledSocket: Socket? = null
    private var pooledIn: BufferedInputStream? = null
    private var pooledOut: OutputStream? = null
    private var pooledTarget: Pair<String, Int>? = null

    fun close() {
        synchronized(connLock) {
            closePooledLocked()
        }
    }

    private fun closePooledLocked() {
        try {
            pooledSocket?.close()
        } catch (_: Exception) {
        }
        pooledSocket = null
        pooledIn = null
        pooledOut = null
        pooledTarget = null
    }

    fun link(method: String, action: String = "", fields: Map<String, String> = emptyMap()): JSONObject {
        val extra = LinkedHashMap<String, String>()
        for ((name, value) in fields) {
            val (header, maxLen) = HelperProtocol.LINK_FIELDS[name] ?: continue
            if (value.isNotEmpty()) {
                if (value.length > maxLen || value.any { it.code < 32 || it.code > 126 }) {
                    throw FlowException("link_field", tr("Check the Orbit Link server address."))
                }
                extra[header] = value
            }
        }
        val path = "/v1/link" + if (action.isNotEmpty()) "/$action" else ""
        return request(method, path, extra = extra, limit = 65536)
    }

    fun unlock(code: String) {
        val result = request("POST", "/v1/unlock", code = code)
        val newToken = result.optString("token", "")
        if (newToken.length != 64 || newToken.any { it !in '0'..'9' && it !in 'a'..'f' }) {
            throw FlowException("protocol", tr("The helper returned an invalid device token."))
        }
        token = newToken
    }

    fun request(
        method: String,
        path: String,
        code: String? = null,
        proof: String? = null,
        extra: Map<String, String> = emptyMap(),
        limit: Int = 8192
    ): JSONObject {
        val headers = LinkedHashMap<String, String>()
        headers["X-Orbit-Play-Client"] = "1"
        headers["Connection"] = "keep-alive"
        headers.putAll(extra)

        if (proof != null) {
            if (proof.length != 64 || proof.any { it !in '0'..'9' && it !in 'a'..'f' }) {
                throw FlowException("review_required", tr("Review setup again before confirming."))
            }
            headers["X-Orbit-Play-Review"] = proof
        }
        if (token.isNotEmpty()) {
            headers["Authorization"] = "Bearer $token"
        }
        if (code != null) {
            if (code.length != 6 || code.any { !it.isDigit() }) {
                throw FlowException("code", tr("Enter the six-digit Orbit Play code from your PS5 notification."))
            }
            headers["X-Orbit-Play-Code"] = code
        }

        val target = via ?: (host to HelperProtocol.PORT)
        val reqBytes = buildString(256) {
            append("$method $path HTTP/1.1\r\n")
            append("Host: ${target.first}:${target.second}\r\n")
            for ((k, v) in headers) {
                append("$k: $v\r\n")
            }
            append("\r\n")
        }.toByteArray(StandardCharsets.US_ASCII)

        synchronized(connLock) {
            for (attempt in 0..1) {
                val reused = pooledSocket != null &&
                    !pooledSocket!!.isClosed &&
                    pooledTarget == target
                if (!reused) {
                    closePooledLocked()
                }
                val socket: Socket
                val inp: BufferedInputStream
                val out: OutputStream
                try {
                    if (reused) {
                        socket = pooledSocket!!
                        socket.soTimeout = timeoutMs
                        inp = pooledIn!!
                        out = pooledOut!!
                    } else {
                        socket = Socket()
                        socket.tcpNoDelay = true
                        socket.connect(InetSocketAddress(target.first, target.second), timeoutMs)
                        socket.soTimeout = timeoutMs
                        inp = BufferedInputStream(socket.getInputStream(), 8192)
                        out = socket.getOutputStream()
                        pooledSocket = socket
                        pooledIn = inp
                        pooledOut = out
                        pooledTarget = target
                    }

                    out.write(reqBytes)
                    out.flush()

                    val rawHeader = readUntilHeaderEnd(inp) ?: throw IOException("EOF before HTTP header")
                    val headerLines = rawHeader.split("\r\n")
                    val statusLine = headerLines.firstOrNull().orEmpty()
                    val statusCode = statusLine.split(' ').getOrNull(1)?.toIntOrNull()
                        ?: throw IOException("Invalid HTTP status: $statusLine")

                    var contentLength = -1
                    var chunked = false
                    var closeAfter = false
                    for (line in headerLines.drop(1)) {
                        val colon = line.indexOf(':')
                        if (colon <= 0) continue
                        val key = line.substring(0, colon).trim().lowercase()
                        val valStr = line.substring(colon + 1).trim()
                        when (key) {
                            "content-length" -> contentLength = valStr.toIntOrNull() ?: -1
                            "transfer-encoding" -> if (valStr.lowercase().contains("chunked")) chunked = true
                            "connection" -> if (valStr.equals("close", ignoreCase = true)) closeAfter = true
                        }
                    }

                    val bodyBytes = if (chunked) {
                        readChunked(inp, limit)
                    } else if (contentLength >= 0) {
                        if (contentLength > limit) {
                            closePooledLocked()
                            throw FlowException("protocol", tr("The helper returned an unexpected response."))
                        }
                        readExact(inp, contentLength)
                    } else {
                        closeAfter = true
                        readBounded(inp, limit)
                    }

                    if (closeAfter) {
                        closePooledLocked()
                    }

                    val data = JSONObject(String(bodyBytes, StandardCharsets.UTF_8))

                    if (statusCode >= 400 && path.startsWith("/v1/link") && data.opt("ok") == false) {
                        val msg = when (path) {
                            "/v1/link/setup" -> tr("The PS5 could not join Orbit Link. Check that it is connected to the internet and that the server address is right.")
                            "/v1/link/invite" -> tr("The PS5 could not get a code from its Orbit Link server. Check that it is connected to the internet.")
                            else -> tr("Orbit Link on the PS5 could not do that. Try again.")
                        }
                        throw FlowException("link_refused", msg)
                    }

                    if (statusCode >= 400) {
                        val errCode = data.optString("code", "helper")
                        val knownMsg = KNOWN_MESSAGES[errCode]?.let { tr(it) }
                        throw FlowException(
                            if (errCode in KNOWN_MESSAGES) errCode else "helper",
                            knownMsg ?: tr("The PS5 helper could not complete that request.")
                        )
                    }

                    return data
                } catch (e: FlowException) {
                    throw e
                } catch (e: IOException) {
                    closePooledLocked()
                    if (reused && attempt == 0) {
                        continue
                    }
                    if (via != null) {
                        throw FlowException("unreachable", tr("The PS5 is not answering through Orbit Link. Keep it on with the Orbit Play helper running."))
                    }
                    val refused = e is ConnectException && (e.message?.contains("ECONNREFUSED") == true || e.message?.contains("refused", ignoreCase = true) == true)
                    throw FlowException("unreachable", tr("The helper is not responding. Keep the PS5 on the same network and run orbit-play.elf."), refused = refused)
                } catch (_: Exception) {
                    closePooledLocked()
                    throw FlowException("protocol", tr("This address did not return a valid Orbit Play helper response."))
                }
            }
            throw FlowException("unreachable", tr("The helper is not responding."))
        }
    }

    private fun readUntilHeaderEnd(inp: java.io.InputStream): String? {
        val buf = ByteArrayOutputStream()
        var state = 0
        while (buf.size() < 16384) {
            val b = inp.read()
            if (b < 0) return null
            buf.write(b)
            state = when (state) {
                0 -> if (b == '\r'.code) 1 else 0
                1 -> if (b == '\n'.code) 2 else if (b == '\r'.code) 1 else 0
                2 -> if (b == '\r'.code) 3 else 0
                3 -> if (b == '\n'.code) return String(buf.toByteArray(), StandardCharsets.ISO_8859_1).removeSuffix("\r\n\r\n") else 0
                else -> 0
            }
        }
        return null
    }

    private fun readExact(inp: java.io.InputStream, count: Int): ByteArray {
        val out = ByteArray(count)
        var offset = 0
        while (offset < count) {
            val n = inp.read(out, offset, count - offset)
            if (n < 0) throw IOException("Unexpected EOF")
            offset += n
        }
        return out
    }

    private fun readBounded(inp: java.io.InputStream, limit: Int): ByteArray {
        val out = ByteArrayOutputStream()
        val buf = ByteArray(2048)
        while (true) {
            val n = inp.read(buf)
            if (n < 0) break
            if (out.size() + n > limit) {
                throw FlowException("protocol", tr("The helper returned an unexpected response."))
            }
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    private fun readChunked(inp: java.io.InputStream, limit: Int): ByteArray {
        val out = ByteArrayOutputStream()
        while (true) {
            val lineBuf = ByteArrayOutputStream()
            while (true) {
                val b = inp.read()
                if (b < 0) throw IOException("EOF in chunk header")
                if (b == '\n'.code) break
                if (b != '\r'.code) lineBuf.write(b)
            }
            val sizeStr = String(lineBuf.toByteArray(), StandardCharsets.US_ASCII).substringBefore(';').trim()
            val chunkSize = sizeStr.toInt(16)
            if (chunkSize == 0) break
            if (out.size() + chunkSize > limit) {
                throw FlowException("protocol", tr("The helper returned an unexpected response."))
            }
            out.write(readExact(inp, chunkSize))
            readExact(inp, 2) // CRLF
        }
        return out.toByteArray()
    }

    companion object {
        private val KNOWN_MESSAGES = mapOf(
            "setup_unavailable" to "This PS5 helper does not offer account setup. No setup changes were made.",
            "review_required" to "The review expired or console settings changed. Review setup again.",
            "snapshot_failed" to "The helper could not read all account settings. Nothing was written. Export diagnostics from Console setup → Profile & connection options.",
            "configuration_unsupported" to "This profile's settings format is not supported. Nothing was changed. Export diagnostics from Console setup → Profile & connection options.",
            "backup_failed" to "The helper could not back up the account settings. Check console storage before retrying setup.",
            "backup_invalid" to "The account-settings backup could not be verified. It was left untouched.",
            "no_backup" to "There is no Orbit Play account-settings backup for this profile.",
            "already_prepared" to "This profile already has a setup backup. Restart the PS5, or choose Restore account settings in Console setup → Profile & connection options.",
            "recovery_required" to "Setup was interrupted. Choose Restore account settings in Console setup → Profile & connection options before continuing.",
            "restore_conflict" to "Account settings changed after setup. Restore stopped to preserve those changes.",
            "locked" to "Enter the code from the PS5 notification to trust this computer.",
            "code" to "That code did not match. Check the PS5 notification.",
            "rate_limit" to "Too many code attempts. Wait one minute before trying again.",
            "inactive" to "Log into the user you want to play as on your PS5.",
            "activation_required" to "Set up Remote Play to create a local account ID for this PS5 profile.",
            "busy" to "The PS5 is already preparing a pairing request. Wait for it to finish.",
            "user_changed" to "The active PS5 user changed. Find the console again before pairing.",
            "native_error" to "The PS5 Remote Play API returned an error. Export diagnostics from Console setup → Profile & connection options.",
            "expired" to "Pairing expired. Try pairing again.",
            "remote_play_disabled" to "Enable Remote Play for this profile using its existing account ID.",
            "session_expired" to "The PS5 profile or connection changed. Find the console again before playing.",
            "live_failed" to "The helper could not prepare the live connection. Export diagnostics from Console setup → Profile & connection options before retrying.",
            "live_recovery" to "The helper could not restore its temporary connection settings. Stop playback and export diagnostics before restarting the helper.",
            "link_home" to "Set up play away from home while this computer is on the same network as the PS5.",
            "link_key" to "The PS5 could not save this computer’s key for play away from home. Check its storage, then try again.",
            "link_busy" to "Orbit Link on the PS5 is busy. Try again in a moment.",
            "link_unavailable" to "Orbit Link could not start on the PS5. Restart the PS5 and run the helper again.",
            "route" to "This PS5 helper does not include play away from home. Update the helper on your PS5.",
            "streaming" to "Someone is streaming from this PS5 or pairing with it. Stop that first, or wait a minute.",
            "game" to "That game is no longer installed on the PS5.",
            "game_failed" to "The PS5 could not start that game.",
            "power_failed" to "The PS5 could not be turned off from here."
        )
    }
}
