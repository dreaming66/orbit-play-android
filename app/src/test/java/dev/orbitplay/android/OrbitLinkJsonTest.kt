package dev.orbitplay.android

import dev.orbitplay.android.link.OrbitLinkManager
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class OrbitLinkJsonTest {
    @Test
    fun forwardsWithNullErrorsAreTreatedAsHealthy() {
        val manager = OrbitLinkManager(File("/tmp/orbit_link_test"))
        val key = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
        val forwards = JSONArray()
        for ((proto, port) in OrbitLinkManager.REMOTE_PLAY_PORTS) {
            forwards.put(
                JSONObject()
                    .put("peer", key)
                    .put("protocol", proto)
                    .put("port", port)
                    .put("listen", "127.0.0.1:$port")
                    .put("error", JSONObject.NULL)
            )
        }
        val status = JSONObject().put("forwards", forwards)
        val (complete, failed) = manager.forwarded(status, key)
        assertTrue(complete)
        assertTrue(failed.isEmpty())
    }

    @Test
    fun forwardsWithRealErrorReportFailedPort() {
        val manager = OrbitLinkManager(File("/tmp/orbit_link_test"))
        val key = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
        val forwards = JSONArray()
        for ((proto, port) in OrbitLinkManager.REMOTE_PLAY_PORTS) {
            val err: Any = if (proto == "udp" && port == 9296) "Address already in use" else JSONObject.NULL
            forwards.put(
                JSONObject()
                    .put("peer", key)
                    .put("protocol", proto)
                    .put("port", port)
                    .put("listen", "127.0.0.1:$port")
                    .put("error", err)
            )
        }
        val status = JSONObject().put("forwards", forwards)
        val (complete, failed) = manager.forwarded(status, key)
        assertTrue(complete)
        assertEquals(listOf(9296), failed)
    }
}
