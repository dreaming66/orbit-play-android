package dev.orbitplay.android.service

import android.util.Log
import dev.orbitplay.android.lib.CreateError
import dev.orbitplay.android.lib.DiscoveryHost
import dev.orbitplay.android.lib.DiscoveryService
import dev.orbitplay.android.lib.DiscoveryServiceOptions
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.net.InetSocketAddress

class DiscoveryManager {
    companion object {
        const val HOSTS_MAX: ULong = 16U
        const val DROP_PINGS: ULong = 3U
        const val PING_MS: ULong = 600U
        const val PORT = 987
    }

    private var discoveryService: DiscoveryService? = null

    private val _discoveryActive = MutableStateFlow(false)
    val discoveryActive: StateFlow<Boolean> get() = _discoveryActive.asStateFlow()

    var active = false
        set(value) {
            field = value
            _discoveryActive.value = value
            updateService()
        }

    private var paused = false

    private val _discoveredHosts = MutableStateFlow<List<DiscoveryHost>>(emptyList())
    val discoveredHosts: StateFlow<List<DiscoveryHost>> get() = _discoveredHosts.asStateFlow()

    fun resume() {
        paused = false
        updateService()
    }

    fun pause() {
        paused = true
        updateService()
    }

    fun dispose() {
        active = false
    }

    fun sendWakeup(host: String, registKeyBase64: String, ps5: Boolean) {
        val raw = try {
            android.util.Base64.decode(registKeyBase64, android.util.Base64.DEFAULT)
        } catch (_: Exception) {
            return
        }
        val end = raw.indexOfFirst { it == 0.toByte() }
        val keyStr = raw.copyOfRange(0, if (end >= 0) end else raw.size).toString(Charsets.UTF_8)
        val credential = try {
            keyStr.toULong(16)
        } catch (e: NumberFormatException) {
            Log.e("DiscoveryManager", "Invalid registKey for wakeup", e)
            return
        }
        DiscoveryService.wakeup(discoveryService, host, credential, ps5)
    }

    private fun updateService() {
        if (active && !paused && discoveryService == null) {
            _discoveredHosts.value = emptyList()
            try {
                discoveryService = DiscoveryService(
                    DiscoveryServiceOptions(
                        HOSTS_MAX,
                        DROP_PINGS,
                        PING_MS,
                        InetSocketAddress("255.255.255.255", PORT)
                    )
                ) { hosts ->
                    _discoveredHosts.value = hosts
                }
            } catch (e: CreateError) {
                Log.e("DiscoveryManager", "Failed to start discovery service: $e")
            }
        } else if ((!active || paused) && discoveryService != null) {
            discoveryService?.dispose()
            discoveryService = null
            if (!active) {
                _discoveredHosts.value = emptyList()
            }
        }
    }
}
