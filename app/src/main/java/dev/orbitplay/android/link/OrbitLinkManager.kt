package dev.orbitplay.android.link

import android.os.Build
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.protocol.FlowException
import org.json.JSONObject
import java.io.File

class OrbitLinkManager(private val dataDir: File) {
    companion object {
        const val PUBLIC_SERVER = "https://link.orbitplay.dev"
        val REMOTE_PLAY_PORTS = listOf(
            "tcp" to 9295,
            "udp" to 9295,
            "udp" to 9296,
            "udp" to 9297,
            "udp" to 9302,
            "tcp" to 34179
        )
    }

    @Volatile
    var startedAtMs: Long = 0L
        private set

    fun isRunning(): Boolean = OrbitLinkNative.nativeIsRunning()

    fun start() {
        synchronized(this) {
            if (isRunning()) return
            dataDir.mkdirs()
            val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifEmpty { "Android" }
            val res = OrbitLinkNative.nativeStart(dataDir.absolutePath, deviceName)
            if (res != 0) {
                throw FlowException("link_failed", tr("Orbit Link could not start on this computer."))
            }
            startedAtMs = System.currentTimeMillis()
        }
    }

    fun stop() {
        synchronized(this) {
            OrbitLinkNative.nativeStop()
        }
    }

    fun status(): JSONObject {
        if (!isRunning()) {
            throw FlowException("link_failed", tr("Orbit Link is not running on this computer."))
        }
        return try {
            JSONObject(OrbitLinkNative.nativeCall("status", "{}"))
        } catch (_: Exception) {
            throw FlowException("link_failed", tr("Orbit Link on this computer did not answer."))
        }
    }

    fun act(action: String, fields: Map<String, String> = emptyMap()): JSONObject? {
        if (!isRunning()) {
            throw FlowException("link_failed", tr("Orbit Link is not running on this computer."))
        }
        val payload = JSONObject()
        fields.forEach { (k, v) -> payload.put(k, v) }
        val result = try {
            JSONObject(OrbitLinkNative.nativeCall(action, payload.toString()))
        } catch (_: Exception) {
            throw FlowException("link_failed", tr("Orbit Link on this computer did not answer."))
        }
        return if (result.optBoolean("ok", false)) result else null
    }

    fun findPeer(status: JSONObject, key: String): JSONObject? {
        val peers = status.optJSONArray("peers") ?: return null
        for (i in 0 until peers.length()) {
            val p = peers.optJSONObject(i) ?: continue
            if (!p.isNull("key") && p.optString("key", "") == key) return p
        }
        return null
    }

    fun firstPs5Peer(status: JSONObject): JSONObject? {
        val peers = status.optJSONArray("peers") ?: return null
        for (i in 0 until peers.length()) {
            val p = peers.optJSONObject(i) ?: continue
            if (!p.isNull("kind") && p.optString("kind", "") == "ps5") return p
        }
        return null
    }

    fun forwarded(status: JSONObject, key: String): Pair<Boolean, List<Int>> {
        val wanted = REMOTE_PLAY_PORTS.toMutableSet()
        val failed = mutableListOf<Int>()
        val forwards = status.optJSONArray("forwards")
        if (forwards != null) {
            for (i in 0 until forwards.length()) {
                val f = forwards.optJSONObject(i) ?: continue
                if (f.isNull("peer") || f.optString("peer", "") != key) continue
                if (f.isNull("protocol")) continue
                val entry = f.optString("protocol", "") to f.optInt("port", -1)
                if (entry in wanted) {
                    wanted.remove(entry)
                    val err = if (f.isNull("error")) "" else f.optString("error", "")
                    if (err.isNotEmpty()) {
                        failed.add(entry.second)
                    }
                }
            }
        }
        return (wanted.isEmpty()) to failed.sorted()
    }

    fun ensureRemotePlayForwards(key: String, checkCancel: () -> Unit) {
        var (complete, failed) = forwarded(status(), key)
        if (!complete) {
            act("add-forward", mapOf("peer" to key, "preset" to "remote-play"))
            val deadline = System.currentTimeMillis() + 2000
            while (System.currentTimeMillis() < deadline) {
                checkCancel()
                val res = forwarded(status(), key)
                complete = res.first
                failed = res.second
                if (complete) break
                Thread.sleep(100)
            }
        }
        if (failed.isNotEmpty() || !complete) {
            val ports = if (failed.isNotEmpty()) failed.joinToString(", ") else "Remote Play"
            throw FlowException(
                "link_ports",
                tr("Another program on this computer is using a Remote Play port ({ports}). Close it, then try again.", "ports" to ports)
            )
        }
    }

    fun reachPeer(key: String, onMessage: (String) -> Unit, checkCancel: () -> Unit) {
        start()
        val started = System.currentTimeMillis()
        var toldStrictWait = false
        while (true) {
            checkCancel()
            val st = status()
            val peer = findPeer(st, key)
            val waitedSec = (System.currentTimeMillis() - started) / 1000.0
            val settled = (System.currentTimeMillis() - startedAtMs) >= 26_000L
            val online = peer?.optBoolean("online", false) == true
            val path = if (peer != null && !peer.isNull("path")) peer.optString("path", "") else ""
            if (online && (path == "direct" || path == "relay")) {
                break
            }
            val serverObj = st.optJSONObject("server")
            val serverState = if (serverObj != null && !serverObj.isNull("state")) serverObj.optString("state", "") else ""
            if (serverState == "removed" || (settled && serverState == "connected" && peer == null)) {
                throw FlowException(
                    "link_removed",
                    tr("This computer is no longer in your PS5’s Orbit Link network. At home, turn on play away from home again in Console setup.")
                )
            }
            if (settled && serverState == "connected" && !online) {
                throw FlowException(
                    "away_offline",
                    tr("Your PS5 isn’t online for play away from home. Keep it on (not in Rest Mode), connected to the internet, with the Orbit Play helper running.")
                )
            }
            if (online && waitedSec >= 20.0 && !toldStrictWait) {
                toldStrictWait = true
                onMessage(tr("Still connecting to your PS5 through Orbit Link. On some networks, such as mobile data, this takes up to a minute."))
            }
            val limitSec = if (online) 60.0 else 30.0
            if (waitedSec >= limitSec) {
                if (online) {
                    throw FlowException(
                        "away_blocked",
                        tr("Orbit Link sees your PS5 but could not connect to it directly. This network or your home router blocks direct connections; try another network.")
                    )
                }
                throw FlowException(
                    "away_unreachable",
                    tr("Orbit Link could not reach its server. Check this computer’s internet connection.")
                )
            }
            Thread.sleep(500)
        }
        ensureRemotePlayForwards(key, checkCancel)
    }
}
