package dev.orbitplay.android.protocol

import android.content.Context
import dev.orbitplay.android.i18n.OrbitI18n.tr
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URLEncoder
import java.nio.charset.StandardCharsets
import java.security.MessageDigest

object PayloadLoader {
    const val MANAGER_PORT = 8084
    const val LOADER_PORT = 9021
    const val NAME = "orbit-play.elf"
    const val UPLOAD_SLOT = "local/orbit-play"
    const val AUTOLOAD_LIMIT = 3500
    const val STOP_BY_HAND = "Stop orbit-play.elf in Payload Manager, or fully restart the PS5 (not Rest Mode) and reload the jailbreak. Then choose Start helper on PS5."

    class UnavailableException : Exception()

    fun portNumber(value: String?, default: Int): Int {
        val text = value?.trim().orEmpty()
        if (text.isEmpty()) return default
        val parsed = text.toIntOrNull()
        if (parsed == null || parsed !in 1..65535) {
            throw FlowException("port", tr("Enter a port number from 1 to 65535."))
        }
        return parsed
    }

    fun bundledHelper(context: Context): ByteArray {
        val data = try {
            context.assets.open(NAME).use { it.readBytes() }
        } catch (_: Exception) {
            throw FlowException("helper_missing", tr("This app has no PS5 helper. Reinstall Orbit Play."))
        }

        try {
            val manifestText = context.assets.open("helper.json").bufferedReader(Charsets.UTF_8).use { it.readText() }
            val manifest = JSONObject(manifestText)
            val expectedSha = manifest.optString("sha256", "")
            val actualSha = MessageDigest.getInstance("SHA-256").digest(data).joinToString("") { "%02x".format(it) }
            if (expectedSha != actualSha) {
                throw FlowException("helper_missing", tr("The included PS5 helper does not match this app. Reinstall Orbit Play."))
            }
        } catch (e: FlowException) {
            throw e
        } catch (_: Exception) {
        }

        if (data.size < 64 || data[0] != 0x7f.toByte() || data[1] != 'E'.code.toByte() ||
            data[2] != 'L'.code.toByte() || data[3] != 'F'.code.toByte() ||
            data[4] != 2.toByte() || data[5] != 1.toByte()
        ) {
            throw FlowException("helper_missing", tr("The included PS5 helper is not a PS5 ELF. Reinstall Orbit Play."))
        }
        val machine = (data[18].toInt() and 0xFF) or ((data[19].toInt() and 0xFF) shl 8)
        if (machine != 62) {
            throw FlowException("helper_missing", tr("The included PS5 helper is not a PS5 ELF. Reinstall Orbit Play."))
        }
        return data
    }

    class PayloadManager(val host: String, val port: Int) {
        fun request(
            path: String,
            body: ByteArray? = null,
            timeoutMs: Int = 15000,
            action: Boolean = false,
            contentType: String = "application/octet-stream"
        ): String {
            val isPost = action || body != null
            val socket = Socket()
            try {
                socket.connect(InetSocketAddress(host, port), timeoutMs)
                socket.soTimeout = timeoutMs

                val head = StringBuilder()
                head.append(if (isPost) "POST" else "GET").append(" $path HTTP/1.1\r\n")
                head.append("Host: $host:$port\r\n")
                head.append("Connection: close\r\n")
                if (isPost) head.append("X-PLDMGR-Request: 1\r\n")
                if (body != null) {
                    head.append("Content-Type: $contentType\r\n")
                    head.append("Content-Length: ${body.size}\r\n")
                }
                head.append("\r\n")

                val out = socket.getOutputStream()
                out.write(head.toString().toByteArray(StandardCharsets.US_ASCII))
                if (body != null) out.write(body)
                out.flush()

                val inp = socket.getInputStream()
                val raw = ByteArrayOutputStream()
                val buf = ByteArray(4096)
                while (raw.size() <= 1024 * 1024 + 16384) {
                    val n = inp.read(buf)
                    if (n < 0) break
                    raw.write(buf, 0, n)
                }
                val bytes = raw.toByteArray()
                val rawStr = String(bytes, StandardCharsets.ISO_8859_1)
                val sep = rawStr.indexOf("\r\n\r\n")
                if (sep < 0) throw IOException("Invalid HTTP response")
                val statusLine = rawStr.substring(0, rawStr.indexOf("\r\n"))
                val statusCode = statusLine.split(' ').getOrNull(1)?.toIntOrNull() ?: 0
                val bodyBytes = bytes.copyOfRange(sep + 4, bytes.size)
                if (statusCode != 200 || bodyBytes.size > 1024 * 1024) {
                    throw FlowException("loader_failed", tr("Payload Manager did not accept the request."))
                }
                return String(bodyBytes, StandardCharsets.UTF_8)
            } finally {
                try {
                    socket.close()
                } catch (_: Exception) {
                }
            }
        }

        data class Listing(val payloads: List<String>, val items: List<Pair<String, String>>)

        fun listing(timeoutMs: Int = 15000): Listing {
            val data = try {
                JSONObject(request("/list_payloads", timeoutMs = timeoutMs))
            } catch (e: FlowException) {
                throw UnavailableException()
            } catch (_: Exception) {
                throw UnavailableException()
            }
            val arr = data.optJSONArray("payloads") ?: throw UnavailableException()
            val payloads = (0 until arr.length()).mapNotNull { i ->
                (arr.opt(i) as? String) ?: throw UnavailableException()
            }
            val itemsArr = data.optJSONArray("items")
            val items = mutableListOf<Pair<String, String>>()
            if (itemsArr != null) {
                for (i in 0 until itemsArr.length()) {
                    val obj = itemsArr.optJSONObject(i) ?: continue
                    val slot = obj.optString("slot", "")
                    val path = obj.optString("path", "")
                    if (slot.isNotEmpty() && path.isNotEmpty()) items.add(slot to path)
                }
            }
            return Listing(payloads, items)
        }

        fun payloads(timeoutMs: Int = 15000): List<String> {
            val data = listing(timeoutMs)
            val uploaded = data.items.filter { it.first == UPLOAD_SLOT }.map { it.second }
            return if (uploaded.size == 1) uploaded else data.payloads
        }

        fun probe() {
            try {
                payloads(timeoutMs = 4000)
            } catch (_: Exception) {
                throw UnavailableException()
            }
        }

        fun store(data: ByteArray) {
            val resp = request("/manage:upload?filename=$NAME&mode=replace", body = data, timeoutMs = 180000)
            if (resp.trim() != "OK") {
                throw FlowException("loader_failed", tr("Payload Manager did not confirm the upload."))
            }
        }

        fun start(data: ByteArray) {
            var stage = "upload"
            try {
                store(data)
                stage = "locate"
                val matches = payloads().filter { it.endsWith("/$NAME") }
                if (matches.isEmpty()) {
                    throw FlowException("loader_failed", tr("The uploaded helper was not listed by Payload Manager. Check Payload Manager on the PS5 before trying again."))
                }
                if (matches.size != 1) {
                    throw FlowException("loader_failed", tr("Payload Manager lists more than one Orbit Play helper. Start it from Payload Manager on the PS5."))
                }
                val target = matches[0]
                val parts = target.split('/')
                if (!target.startsWith("/") || target.length > 1024 ||
                    target.any { it.code < 32 || it == '\\' } ||
                    parts.any { it == "." || it == ".." }
                ) {
                    throw FlowException("loader_failed", tr("Payload Manager returned an invalid helper path."))
                }
                stage = "launch"
                val encodedPath = parts.joinToString("/") { URLEncoder.encode(it, "UTF-8").replace("+", "%20") }
                if (request("/loadpayload:$encodedPath", action = true).trim() != "OK") {
                    throw FlowException("launch_unconfirmed", "")
                }
            } catch (e: FlowException) {
                if (stage == "launch") {
                    throw FlowException("launch_unconfirmed", tr("Payload Manager received the helper but did not confirm starting it. Check Payload Manager on the PS5 before trying again."))
                }
                throw e
            } catch (_: Exception) {
                if (stage == "launch") {
                    throw FlowException("launch_unconfirmed", tr("Payload Manager received the helper but did not confirm starting it. Check Payload Manager on the PS5 before trying again."))
                }
                throw FlowException("loader_failed", tr("Payload Manager stopped responding while receiving the helper. Nothing was started. Check the PS5, then try again."))
            }
        }

        fun stop(pid: Int) {
            val ok = try {
                val reply = JSONObject(request("/process_kill?pid=$pid", action = true, timeoutMs = 15000))
                reply.optBoolean("ok", false)
            } catch (_: Exception) {
                false
            }
            if (!ok) {
                throw FlowException("replace_manual", tr("Payload Manager could not stop the running helper. {how}", "how" to tr(STOP_BY_HAND)))
            }
        }

        private fun autoload(): Pair<Boolean, List<String>> {
            val data = try {
                JSONObject(request("/get_config", timeoutMs = 8000))
            } catch (_: Exception) {
                null
            }
            if (data == null || !data.has("AUTOLOAD_ENABLED") || !data.has("AUTOLOAD_LIST")) {
                throw FlowException("autostart_unsupported", tr("Payload Manager on this PS5 did not show its Autoload setting. Update Payload Manager, then try again."))
            }
            val enabled = data.optBoolean("AUTOLOAD_ENABLED", false)
            val entries = data.optString("AUTOLOAD_LIST", "")
                .split(',')
                .map { it.trim() }
                .filter { it.isNotEmpty() }
            return enabled to entries
        }

        private fun namesHelper(entry: String, listing: Listing): Boolean {
            if (entry == NAME || entry == UPLOAD_SLOT || entry.endsWith("/$NAME")) return true
            return listing.items.any { it.first == entry && it.second.endsWith("/$NAME") }
        }

        private fun repeatable(entry: String): Boolean =
            entry.isNotEmpty() && entry.length <= 255 && entry.all { it.code in 32..126 && it != '"' && it != '\\' }

        private fun autostartState(enabled: Boolean, entries: List<String>, listing: Listing): String {
            if (entries.none { namesHelper(it, listing) }) return "off"
            return if (enabled) "on" else "listed"
        }

        private fun notAnswering(): String =
            tr("Payload Manager is not answering on this PS5 (port {port}). Auto-start is set through Payload Manager: load the jailbreak and Payload Manager, then try again.", "port" to port)

        fun setAutostart(on: Boolean, data: ByteArray?): String {
            try {
                var (enabled, entries) = autoload()
                var listing = listing(timeoutMs = 8000)
                val mine = entries.filter { namesHelper(it, listing) }
                val others = entries.filter { it !in mine }
                val enable = on && !enabled && others.all { it.startsWith("!") }

                if ((on && mine.isEmpty()) || (!on && mine.isNotEmpty()) || enable) {
                    if (entries.joinToString(",").length > AUTOLOAD_LIMIT || !entries.all { repeatable(it) }) {
                        val msg = if (on) {
                            tr("Orbit Play can’t safely change this PS5’s Autoload list. Add orbit-play.elf to Autoload in Payload Manager on the PS5 instead.")
                        } else {
                            tr("Orbit Play can’t safely change this PS5’s Autoload list. Remove orbit-play.elf from Autoload in Payload Manager on the PS5 instead.")
                        }
                        throw FlowException("autostart_manual", msg)
                    }
                }

                if (on && (mine.isEmpty() || NAME in mine || UPLOAD_SLOT in mine)) {
                    try {
                        store(data ?: throw FlowException("helper_missing", tr("This app has no PS5 helper.")))
                    } catch (e: FlowException) {
                        throw FlowException("autostart_failed", tr("Payload Manager did not take the helper, so nothing was changed. Check Payload Manager on the PS5, then try again."))
                    }
                }

                if (on && mine.isEmpty()) {
                    listing = listing(timeoutMs = 8000)
                    if (listing.payloads.none { it.endsWith("/$NAME") }) {
                        throw FlowException("autostart_failed", tr("Payload Manager did not list the helper it was sent, so nothing was changed. Check Payload Manager on the PS5, then try again."))
                    }
                    val slots = listing.items.map { it.first }
                    entries = entries + if (UPLOAD_SLOT in slots) UPLOAD_SLOT else NAME
                } else if (!on) {
                    entries = others
                }

                if ((on && mine.isEmpty()) || (!on && mine.isNotEmpty()) || enable) {
                    val body = JSONObject()
                    if (enable) body.put("AUTOLOAD_ENABLED", true)
                    body.put("AUTOLOAD_LIST", entries.joinToString(","))
                    try {
                        request("/set_config", body = body.toString().toByteArray(StandardCharsets.US_ASCII), contentType = "application/json")
                    } catch (e: FlowException) {
                        throw FlowException("autostart_failed", tr("Payload Manager did not save the change. Check Payload Manager on the PS5, then try again."))
                    }
                }

                val (afterEnabled, afterEntries) = autoload()
                val state = autostartState(afterEnabled, afterEntries, listing(timeoutMs = 8000))
                if ((state == "off") == on) {
                    throw FlowException("autostart_failed", tr("Payload Manager did not keep the change. Check Payload Manager on the PS5, then try again."))
                }
                return state
            } catch (e: FlowException) {
                throw e
            } catch (_: Exception) {
                throw FlowException("autostart_unavailable", notAnswering())
            }
        }
    }

    fun sendToLoader(host: String, port: Int, data: ByteArray) {
        val socket = Socket()
        try {
            socket.connect(InetSocketAddress(host, port), 4000)
        } catch (_: IOException) {
            throw UnavailableException()
        }
        try {
            socket.soTimeout = 30000
            socket.getOutputStream().write(data)
            socket.getOutputStream().flush()
            socket.shutdownOutput()
        } catch (_: IOException) {
            throw FlowException("launch_unconfirmed", tr("The ELF loader connection ended without confirming the helper. Check the PS5, then choose Find console before trying another launch."))
        } finally {
            try {
                socket.close()
            } catch (_: Exception) {
            }
        }
    }

    fun startHelper(host: String, data: ByteArray, managerPort: Int = MANAGER_PORT, loaderPort: Int = LOADER_PORT): String {
        val manager = PayloadManager(host, managerPort)
        return try {
            manager.probe()
            manager.start(data)
            "payload-manager"
        } catch (_: UnavailableException) {
            try {
                sendToLoader(host, loaderPort, data)
                "elf-loader"
            } catch (_: UnavailableException) {
                throw FlowException(
                    "loader_unreachable",
                    tr(
                        "Neither Payload Manager (port {manager_port}) nor an ELF loader (port {loader_port}) answered at {host}. Load the jailbreak and open Payload Manager on the PS5, or enable an ELF loader, then try again.",
                        "manager_port" to managerPort,
                        "loader_port" to loaderPort,
                        "host" to host
                    )
                )
            }
        }
    }
}
