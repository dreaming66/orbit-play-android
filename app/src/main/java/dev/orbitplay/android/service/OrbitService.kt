package dev.orbitplay.android.service

import android.content.Context
import android.util.Base64
import dev.orbitplay.android.BuildConfig
import dev.orbitplay.android.data.*
import dev.orbitplay.android.i18n.OrbitI18n
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.lib.*
import dev.orbitplay.android.lib.Target
import dev.orbitplay.android.link.OrbitLinkManager
import dev.orbitplay.android.protocol.FlowException
import dev.orbitplay.android.protocol.HelperClient
import dev.orbitplay.android.protocol.HelperProtocol
import dev.orbitplay.android.protocol.PayloadLoader
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

enum class OrbitStage {
    FIND,
    TRUST,
    PAIR,
    READY,
    PAIRING,
    SETUP,
    ACTIVATION,
    RECOVERY,
    SETUP_UNAVAILABLE
}

data class OrbitUiState(
    val stage: OrbitStage = OrbitStage.FIND,
    val host: String = "",
    val user: String? = null,
    val message: String = "",
    val error: String? = null,
    val busy: Boolean = false,
    val cancellable: Boolean = false,
    val version: String = BuildConfig.VERSION_NAME,
    val helperVersion: String? = null,
    val firmware: String? = null,
    val firmwareTested: Boolean = false,
    val canPrepare: Boolean = false,
    val canRestore: Boolean = false,
    val preparation: PreparationPreview? = null,
    val managerPort: Int = PayloadLoader.MANAGER_PORT,
    val loaderPort: Int = PayloadLoader.LOADER_PORT,
    val autostartState: String? = null,
    val games: List<InstalledGame> = emptyList(),
    val selectedGameId: String = "",
    val consoles: List<ConsoleRow> = emptyList(),
    val settings: PlaybackSettings = PlaybackSettings(),
    val linkInfo: LinkStatusInfo = LinkStatusInfo(),
    val languageCode: String = "en",
    val updateCheckEnabled: Boolean = true,
    val availableUpdateVersion: String? = null,
    val activeRegistration: SavedRegistration? = null,
    val activeRoute: String? = null,
    val sessionProof: String? = null
)

class OrbitService(context: Context) {
    private val appContext = context.applicationContext
    val store = OrbitStore(appContext)
    val linkManager = OrbitLinkManager(store.linkDir)
    val discoveryManager = DiscoveryManager()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Any()

    private var saved: JSONObject = store.loadRaw()
    private var preferences: PlaybackSettings = store.loadSettings(saved)

    private var helper: HelperClient? = null
    private var statusJson: JSONObject? = null
    private var preview: PreparationPreview? = null
    private var protocolVersion = 0
    private var helperVersion: String? = null
    private var firmware: String? = null
    private var liveRepair: Boolean? = null
    private var setupAvailable = false
    private var linkAvailable = false
    private var route: String? = null
    private var games: List<InstalledGame>? = null
    private var linkPeer: JSONObject? = null
    private var sessionProof: String? = null
    private var sessionRenewAtMs = 0L

    private val passcodes = mutableMapOf<String, String>()
    private val events = ArrayDeque<JSONObject>(80)
    private val earlierEvents: List<JSONObject>
    private val startedAtSec = System.currentTimeMillis() / 1000L
    private val startedMonotonicMs = System.currentTimeMillis()
    private val cancelFlag = AtomicBoolean(false)
    private var activeJob: Job? = null
    private var linkWatcherJob: Job? = null
    private var updateWatcherJob: Job? = null

    private var currentStage = OrbitStage.FIND
    private var currentMessage = ""
    private var currentError: String? = null
    private var currentBusy = false
    private var currentUser: String? = null

    private val _uiState = MutableStateFlow(OrbitUiState())
    val uiState: StateFlow<OrbitUiState> = _uiState.asStateFlow()

    companion object {
        private val TESTED_FIRMWARE = setOf("13.60")
        private const val LINK_PLACEHOLDER = "10.255.255.254"
        private val KEY_REGEX = Regex("[0-9a-f]{64}")
        private val LINK_KEY_REGEX = Regex("[A-Za-z0-9+/]{43}=")
        private val TITLE_REGEX = Regex("[A-Z]{4}[0-9]{5}")
        private val VERSION_REGEX = Regex("[0-9]+\\.[0-9]+\\.[0-9]+(?:-(?:alpha|beta|rc)\\.[0-9]+)?")
        private const val UPDATES_INTERVAL_SEC = 86400L
    }

    init {
        val lang = saved.optString("language", "")
        OrbitI18n.init(appContext, lang.ifEmpty { null })
        if (!saved.has("updates")) {
            saved.put("updates", JSONObject().put("enabled", true))
        }
        earlierEvents = store.loadEvents().takeLast(400)
        store.appendEvent(
            JSONObject()
                .put("time", startedAtSec)
                .put("operation", "app")
                .put("result", "started")
                .put("version", BuildConfig.VERSION_NAME)
        )
        publishState()
        startBackgroundWatchers()
    }

    private fun startBackgroundWatchers() {
        if (savedLink() != null) {
            scope.launch {
                try {
                    startLinkAndWatch()
                } catch (_: Exception) {
                    record("link_start", "failed")
                }
            }
        }
        updateWatcherJob = scope.launch {
            while (isActive) {
                try {
                    checkUpdatesInternal()
                } catch (_: Exception) {
                }
                delay(3600_000L)
            }
        }
    }

    fun shutdown() {
        cancelFlag.set(true)
        activeJob?.cancel()
        linkWatcherJob?.cancel()
        updateWatcherJob?.cancel()
        discoveryManager.dispose()
        linkManager.stop()
        scope.cancel()
    }

    private fun save() {
        store.saveRaw(saved)
    }

    private fun publishState() {
        synchronized(lock) {
            val selectedHost = saved.optString("host", "")
            val activeReg = store.regFromJson(saved.optJSONObject("registration"))
            val (mPort, lPort) = loaderPorts()
            val linkCfg = savedLink()
            val anyLink = anyLink()
            val peer = if (linkCfg != null) linkPeer else null
            val rtt = peer?.takeIf { !it.isNull("rtt_ms") }?.optInt("rtt_ms", -1)?.takeIf { it in 0..99999 }
            val path = peer?.takeIf { !it.isNull("path") }?.optString("path", "")?.takeIf { it == "direct" || it == "relay" }
            val linkInfo = LinkStatusInfo(
                available = linkAvailable,
                configured = linkCfg != null,
                route = route,
                elsewhere = linkCfg == null && anyLink != null,
                online = peer?.optBoolean("online", false) == true,
                path = path,
                rttMs = rtt
            )

            val updatesObj = saved.optJSONObject("updates")
            val updateEnabled = updatesObj?.optBoolean("enabled", true) != false
            val latestVer = updatesObj?.takeIf { !it.isNull("latest") }?.optString("latest", "")?.takeIf { it.isNotEmpty() && isNewerVersion(it, BuildConfig.VERSION_NAME) }

            _uiState.value = OrbitUiState(
                stage = currentStage,
                host = selectedHost,
                user = currentUser,
                message = currentMessage,
                error = currentError,
                busy = currentBusy,
                cancellable = currentBusy && (currentStage == OrbitStage.PAIRING || currentStage == OrbitStage.FIND || currentStage == OrbitStage.READY),
                version = BuildConfig.VERSION_NAME,
                helperVersion = helperVersion,
                firmware = firmware,
                firmwareTested = firmware in TESTED_FIRMWARE,
                canPrepare = setupAvailable && protocolVersion >= 2 && statusJson != null && helperVersion == BuildConfig.VERSION_NAME,
                canRestore = protocolVersion >= 2 && statusJson != null && helperVersion == BuildConfig.VERSION_NAME,
                preparation = preview,
                managerPort = mPort,
                loaderPort = lPort,
                autostartState = autostartStateFor(selectedHost),
                games = games.orEmpty(),
                selectedGameId = chosenGame(),
                consoles = consolesSnapshot(),
                settings = preferences,
                linkInfo = linkInfo,
                languageCode = OrbitI18n.currentLanguage(),
                updateCheckEnabled = updateEnabled,
                availableUpdateVersion = if (updateEnabled) latestVer else null,
                activeRegistration = activeReg,
                activeRoute = route,
                sessionProof = sessionProof
            )
        }
    }

    private fun record(operation: String, result: String, nativeCode: Int? = null, key: Int? = null, step: Int? = null, code: String? = null) {
        val sec = ((System.currentTimeMillis() - startedMonotonicMs) / 1000L).toInt()
        val ev = JSONObject().put("seconds", sec).put("operation", operation).put("result", result)
        if (nativeCode != null) ev.put("native_code", nativeCode)
        if (key != null && key >= 0) ev.put("registry_key", key)
        if (step != null && step in 0..10) ev.put("preparation_step", step)
        if (!code.isNullOrEmpty()) ev.put("code", code)
        synchronized(lock) {
            if (events.size >= 80) events.removeFirst()
            events.addLast(ev)
        }
        val persisted = JSONObject(ev.toString())
        persisted.remove("seconds")
        persisted.put("time", System.currentTimeMillis() / 1000L)
        store.appendEvent(persisted)
    }

    fun stopCurrentOperation() {
        cancelFlag.set(true)
        synchronized(lock) {
            currentMessage = tr("Stopping…")
        }
        publishState()
    }

    private fun checkCancel() {
        if (cancelFlag.get()) {
            throw FlowException("cancelled", tr("Stopped. Ready to try again."))
        }
    }

    private fun runBusy(actionName: String, block: () -> Unit) {
        synchronized(lock) {
            if (currentBusy) {
                currentError = "busy"
                currentMessage = tr("Wait for the current operation to finish.")
                publishState()
                return
            }
            currentBusy = true
            cancelFlag.set(false)
            currentError = null
            currentMessage = ""
        }
        publishState()

        activeJob = scope.launch {
            try {
                block()
                record(actionName, "ok")
            } catch (e: FlowException) {
                handleFlowError(e)
                record(actionName, if (e.code == "cancelled") "stopped" else "failed", nativeCode = e.nativeCode, code = e.code)
                if (e.code != "cancelled" && protocolVersion >= 2 && helper != null) {
                    try {
                        val diag = helper!!.request("GET", "/v1/diagnostics")
                        record("helper_pair", "diagnostic", nativeCode = diag.optInt("native_code").takeIf { diag.has("native_code") })
                        if (diag.has("preparation_native_code")) {
                            record(
                                "helper_preparation", "diagnostic",
                                nativeCode = diag.optInt("preparation_native_code"),
                                key = diag.optInt("preparation_key").takeIf { diag.has("preparation_key") },
                                step = diag.optInt("preparation_step").takeIf { diag.has("preparation_step") }
                            )
                        }
                        if (diag.has("live_native_code")) {
                            record(
                                "helper_live", "diagnostic",
                                nativeCode = diag.optInt("live_native_code"),
                                step = diag.optInt("live_step").takeIf { diag.has("live_step") }
                            )
                        }
                    } catch (_: Exception) {
                    }
                }
            } catch (_: CancellationException) {
                handleFlowError(FlowException("cancelled", tr("Stopped. Ready to try again.")))
            } catch (_: Exception) {
                handleFlowError(FlowException("internal", tr("Orbit Play could not finish. Find the console again and retry.")))
                record(actionName, "internal")
            } finally {
                synchronized(lock) {
                    currentBusy = false
                }
                publishState()
            }
        }
    }

    private fun handleFlowError(e: FlowException) {
        synchronized(lock) {
            currentError = if (e.code == "cancelled") null else e.code
            currentMessage = e.message
            when (e.code) {
                "locked" -> currentStage = OrbitStage.TRUST
                "recovery_required" -> currentStage = OrbitStage.RECOVERY
                "remote_play_disabled" -> currentStage = OrbitStage.SETUP
                "activation_required" -> currentStage = OrbitStage.ACTIVATION
                "setup_unavailable" -> currentStage = OrbitStage.SETUP_UNAVAILABLE
                else -> if (currentStage == OrbitStage.PAIRING) {
                    currentStage = OrbitStage.PAIR
                }
            }
        }
    }

    // ---- Saved consoles ----

    private fun consoleRecords(): JSONObject {
        return saved.optJSONObject("consoles") ?: JSONObject()
    }

    private fun savedToken(host: String): String {
        val currentHost = saved.optString("host", "")
        val rec = if (currentHost == host) saved else consoleRecords().optJSONObject(host)
        return rec?.optString("token", "") ?: ""
    }

    private fun selectConsole(host: String) {
        val current = saved.optString("host", "")
        if (current == host) return
        val records = JSONObject(consoleRecords().toString())
        if (current.isNotEmpty()) {
            val prev = JSONObject()
            for (k in listOf("name", "token", "identity", "game", "mac_hex", "manual_chiaki")) {
                if (saved.has(k)) prev.put(k, saved.get(k))
            }
            records.put(current, prev)
        }
        val next = records.optJSONObject(host) ?: JSONObject()
        records.remove(host)
        for (k in listOf("name", "token", "identity", "game", "mac_hex", "manual_chiaki", "registration")) {
            saved.remove(k)
        }
        saved.put("host", host)
        val keys = next.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            saved.put(k, next.get(k))
        }
        val registrations = saved.optJSONObject("registrations")
        val nextIdentity = next.optString("identity", "")
        if (registrations != null && nextIdentity.isNotEmpty()) {
            val reg = registrations.optJSONObject("$host:$nextIdentity")
            if (reg != null) saved.put("registration", reg)
        }
        if (records.length() > 0) saved.put("consoles", records) else saved.remove("consoles")
    }

    private fun consolesSnapshot(): List<ConsoleRow> {
        val regs = saved.optJSONObject("registrations") ?: JSONObject()
        val linkCfg = anyLink()
        val selected = saved.optString("host", "")
        val items = mutableListOf<Pair<String, JSONObject>>()
        if (selected.isNotEmpty()) items.add(selected to saved)
        val others = consoleRecords()
        val keys = others.keys()
        while (keys.hasNext()) {
            val h = keys.next()
            val obj = others.optJSONObject(h) ?: continue
            items.add(h to obj)
        }
        return items.map { (host, rec) ->
            val sig = rec.optString("identity", "")
            val reg = if (sig.isNotEmpty()) regs.optJSONObject("$host:$sig") else null
            val paired = reg != null
            ConsoleRow(
                host = host,
                name = rec.optString("name", ""),
                consoleName = if (paired) reg!!.optString("nickname", "") else "",
                selected = host == selected,
                paired = paired,
                away = linkCfg != null && linkCfg.host == host,
                macHex = rec.optString("mac_hex", ""),
                isManualChiaki = rec.optBoolean("manual_chiaki", false)
            )
        }
    }

    fun selectSavedConsole(host: String) {
        synchronized(lock) {
            selectConsole(host)
            save()
            val reg = store.regFromJson(saved.optJSONObject("registration"))
            currentStage = if (reg != null) OrbitStage.READY else OrbitStage.FIND
            currentError = null
            currentMessage = ""
        }
        publishState()
    }

    fun renameConsole(host: String, newName: String) {
        val clean = newName.trim().replace(Regex("\\s+"), " ").take(40)
        synchronized(lock) {
            if (saved.optString("host") == host) {
                if (clean.isNotEmpty()) saved.put("name", clean) else saved.remove("name")
            } else {
                val records = consoleRecords()
                val rec = records.optJSONObject(host) ?: return
                if (clean.isNotEmpty()) rec.put("name", clean) else rec.remove("name")
                records.put(host, rec)
                saved.put("consoles", records)
            }
            save()
            currentMessage = if (clean.isNotEmpty()) tr("Name saved.") else tr("Name removed.")
        }
        publishState()
    }

    fun removeConsole(host: String) {
        runBusy("remove") {
            synchronized(lock) { currentMessage = tr("Removing this PS5…") }
            publishState()
            forgetOnConsole(host, savedToken(host))
            val linkCfg = anyLink()
            if (linkCfg != null && linkCfg.host == host) {
                try {
                    if (linkManager.isRunning() || savedLink() != null) {
                        linkManager.start()
                        linkManager.act("leave")
                    }
                } catch (_: Exception) {
                }
                linkManager.stop()
                saved.remove("link")
            }
            val regs = saved.optJSONObject("registrations")
            if (regs != null) {
                val toDrop = mutableListOf<String>()
                val keys = regs.keys()
                while (keys.hasNext()) {
                    val k = keys.next()
                    if (k.startsWith("$host:")) toDrop.add(k)
                }
                toDrop.forEach { regs.remove(it) }
            }
            saved.optJSONObject("autostart")?.remove(host)
            val wasSelected = saved.optString("host") == host
            if (wasSelected) {
                for (k in listOf("host", "name", "token", "identity", "game", "mac_hex", "manual_chiaki", "registration")) {
                    saved.remove(k)
                }
            } else {
                val records = consoleRecords()
                records.remove(host)
                if (records.length() == 0) saved.remove("consoles")
            }
            save()
            if (wasSelected || helper?.host == host) {
                changeConsoleInternal()
            }
            synchronized(lock) { currentMessage = tr("That PS5 was removed from this computer.") }
        }
    }

    private fun forgetOnConsole(host: String, token: String) {
        if (token.isEmpty()) return
        try {
            val h = HelperClient(host, token, timeoutMs = 2000)
            h.request("POST", "/v1/trust/forget")
        } catch (_: Exception) {
        }
    }

    fun forgetAll() {
        runBusy("forget") {
            synchronized(lock) { currentMessage = tr("Removing saved connections…") }
            publishState()
            val selected = saved.optString("host", "")
            val allHosts = mutableListOf<String>()
            if (selected.isNotEmpty()) allHosts.add(selected)
            val others = consoleRecords().keys()
            while (others.hasNext()) allHosts.add(others.next())
            allHosts.forEach { forgetOnConsole(it, savedToken(it)) }

            try {
                if (anyLink() != null || linkManager.isRunning()) {
                    linkManager.start()
                    linkManager.act("leave")
                }
            } catch (_: Exception) {
            }
            linkManager.stop()
            val keptLang = saved.optString("language", "")
            val keptUpdates = saved.optJSONObject("updates") ?: JSONObject().put("enabled", true)
            saved = JSONObject()
                .put("settings", store.settingsToJson(preferences))
                .put("updates", keptUpdates)
            if (keptLang.isNotEmpty()) saved.put("language", keptLang)
            save()
            changeConsoleInternal()
            synchronized(lock) {
                currentMessage = tr("Saved connections removed from this computer.")
            }
        }
    }

    private fun changeConsoleInternal() {
        helper?.close()
        helper = null
        statusJson = null
        preview = null
        protocolVersion = 0
        route = null
        linkAvailable = false
        helperVersion = null
        firmware = null
        liveRepair = null
        games = null
        synchronized(lock) {
            currentStage = OrbitStage.FIND
            currentUser = null
            currentMessage = ""
            currentError = null
        }
    }

    fun changeConsole() {
        changeConsoleInternal()
        publishState()
    }

    // ---- Helper Protocol v3 ----

    private fun identityOf(obj: JSONObject): String {
        return try {
            val raw = Base64.decode(obj.getString("account_id"), Base64.DEFAULT)
            val userId = obj.getInt("user_id")
            if (raw.size != 8) throw IllegalArgumentException()
            val md = MessageDigest.getInstance("SHA-256")
            md.update(raw)
            md.update(userId.toString().toByteArray(Charsets.UTF_8))
            md.digest().joinToString("") { "%02x".format(it) }
        } catch (_: Exception) {
            throw FlowException("protocol", tr("The helper returned invalid user information."))
        }
    }

    private fun checkHelperVersion() {
        val h = helper ?: throw FlowException("state", tr("Find the console first."))
        protocolVersion = 0
        helperVersion = null
        setupAvailable = false
        val health = h.request("GET", "/v1/health")
        if (health.optString("app") != "orbit-play" || health.optInt("protocol", 0) != 3) {
            throw FlowException("protocol", tr("This is not a compatible Orbit Play helper."))
        }
        protocolVersion = health.optInt("protocol", 0)
        setupAvailable = health.optBoolean("setup_available", false)
        linkAvailable = health.optBoolean("link", false)
        val ver = health.optString("version", "")
        if (ver.length <= 48 && VERSION_REGEX.matches(ver)) {
            helperVersion = ver
        }
        if (helperVersion != BuildConfig.VERSION_NAME) {
            statusJson = null
            preview = null
            synchronized(lock) {
                currentStage = OrbitStage.FIND
                currentUser = null
            }
            throw FlowException(
                "version_mismatch",
                tr(
                    "App {version}; running PS5 helper {value1}. Choose Replace helper on PS5 to stop it and start the {version_} helper.",
                    "version" to BuildConfig.VERSION_NAME,
                    "value1" to (helperVersion ?: "unknown"),
                    "version_" to BuildConfig.VERSION_NAME
                )
            )
        }
    }

    private fun refreshInternal(): String {
        checkHelperVersion()
        val h = helper!!
        val status = h.request("GET", "/v1/status")
        val sig = identityOf(status)
        selectConsole(h.host)
        val regs = saved.optJSONObject("registrations") ?: JSONObject()
        val regKey = "${h.host}:$sig"
        val regObj = regs.optJSONObject(regKey)
        val tokenToSave = if (route == "away") saved.optString("token", "") else h.token
        saved.put("host", h.host)
        if (tokenToSave.isNotEmpty()) saved.put("token", tokenToSave)
        saved.put("identity", sig)
        if (regObj != null) {
            regObj.put("host", h.host)
            saved.put("registration", regObj)
        } else {
            saved.remove("registration")
        }
        saved.put("registrations", regs)
        save()

        statusJson = status
        val fw = status.optString("firmware", "")
        firmware = fw.takeIf { Regex("[0-9]{1,2}\\.[0-9]{2}").matches(it) }
        synchronized(lock) {
            currentUser = status.optString("user", "Local user").take(64)
            currentStage = if (regObj != null) OrbitStage.READY else OrbitStage.PAIR
            currentMessage = ""
            currentError = null
        }
        if (games == null) {
            loadGames()
        }
        if (status.optBoolean("preparation_pending", false)) {
            throw FlowException("recovery_required", tr("Restore the saved account settings before trying setup again. Your account ID will stay the same."))
        }
        val activated = status.optBoolean("activated", false)
        val rpEnabled = status.optBoolean("remote_play_enabled", true)
        if ((!activated || !rpEnabled) && !setupAvailable) {
            throw FlowException("setup_unavailable", tr("This PS5 helper does not offer account setup. No setup changes were made."))
        }
        if (!activated) {
            throw FlowException("activation_required", tr("Set up Remote Play for this PS5 profile before pairing."))
        }
        if (!rpEnabled) {
            throw FlowException("remote_play_disabled", tr("Enable Remote Play for this profile using its existing account ID."))
        }
        return sig
    }

    fun findConsole(hostInput: String) {
        runBusy("find") {
            findInternal(hostInput)
        }
    }

    private fun findInternal(hostInput: String) {
        val host = HelperProtocol.lanAddress(hostInput)
        val token = savedToken(host)
        val h = HelperClient(host, token)
        helper?.close()
        helper = h
        statusJson = null
        preview = null
        protocolVersion = 0
        helperVersion = null
        firmware = null
        liveRepair = null
        games = null
        setupAvailable = false
        val away = savedLink(host) != null
        if (away) h.timeoutMs = 1200

        synchronized(lock) {
            currentStage = OrbitStage.FIND
            saved.put("host", host)
            currentUser = null
        }
        publishState()

        route = "home"
        try {
            refreshInternal()
        } catch (e: FlowException) {
            if (e.code != "unreachable") throw e
            route = null
            val missing = FlowException(
                "unreachable",
                tr("No Orbit Play helper answered at this address. Choose Start helper on PS5 to send it, or run orbit-play.elf with your payload loader.")
            )
            if (!away) throw missing
            try {
                findAway(host)
            } catch (awayError: FlowException) {
                if (e.refused && awayError.code == "away_offline") throw missing
                throw awayError
            }
        } finally {
            h.timeoutMs = 6000
        }
    }

    fun launchHelper(hostInput: String, managerPortStr: String?, loaderPortStr: String?) {
        runBusy("launch") {
            val host = HelperProtocol.lanAddress(hostInput)
            val (defM, defL) = loaderPorts()
            val mPort = PayloadLoader.portNumber(managerPortStr, defM)
            val lPort = PayloadLoader.portNumber(loaderPortStr, defL)
            val probe = HelperClient(host, savedToken(host))
            helper?.close()
            helper = probe
            statusJson = null
            preview = null
            protocolVersion = 0
            helperVersion = null
            firmware = null
            liveRepair = null
            games = null
            setupAvailable = false

            synchronized(lock) {
                saved.put("host", host)
                currentStage = OrbitStage.FIND
                currentUser = null
            }
            publishState()

            val alreadyRunning = try {
                probe.request("GET", "/v1/health")
                true
            } catch (e: FlowException) {
                if (e.code != "unreachable") throw e
                false
            }
            if (alreadyRunning) {
                findInternal(host)
                return@runBusy
            }

            val elf = PayloadLoader.bundledHelper(appContext)
            synchronized(lock) { currentMessage = tr("Sending the Orbit Play helper to your PS5…") }
            publishState()

            var launchError: FlowException? = null
            val method = try {
                PayloadLoader.startHelper(host, elf, mPort, lPort)
            } catch (e: FlowException) {
                if (e.code != "launch_unconfirmed") throw e
                launchError = e
                "unconfirmed"
            }
            record("launch", method)
            synchronized(lock) { currentMessage = tr("Waiting for the helper to start…") }
            publishState()

            val deadline = System.currentTimeMillis() + 20_000L
            while (true) {
                checkCancel()
                try {
                    probe.request("GET", "/v1/health")
                    break
                } catch (e: FlowException) {
                    if (e.code != "unreachable") throw e
                    if (System.currentTimeMillis() >= deadline) {
                        if (launchError != null) throw launchError
                        throw FlowException("launch_timeout", tr("The helper was sent but has not answered yet. Check the PS5 for a message, then choose Find console."))
                    }
                }
                Thread.sleep(500)
            }
            saved.put("loader", JSONObject().put("manager_port", mPort).put("loader_port", lPort))
            save()
            findInternal(host)
        }
    }

    fun replaceHelper(hostInput: String, managerPortStr: String?, loaderPortStr: String?) {
        runBusy("replace") {
            val host = HelperProtocol.lanAddress(hostInput)
            val (defM, defL) = loaderPorts()
            val mPort = PayloadLoader.portNumber(managerPortStr, defM)
            val lPort = PayloadLoader.portNumber(loaderPortStr, defL)
            val token = savedToken(host)
            val probe = HelperClient(host, token)

            synchronized(lock) {
                saved.put("host", host)
                currentStage = OrbitStage.FIND
                currentUser = null
                currentMessage = tr("Stopping the helper on your PS5…")
            }
            publishState()

            val health = try {
                probe.request("GET", "/v1/health")
            } catch (e: FlowException) {
                if (e.code != "unreachable") throw e
                null
            }
            if (health != null) {
                var stopped = false
                if (token.isNotEmpty()) {
                    try {
                        probe.request("POST", "/v1/quit")
                        stopped = true
                    } catch (e: FlowException) {
                        if (e.code == "streaming") {
                            throw FlowException("streaming", tr("Someone is streaming from this PS5 or pairing with it. Stop that first, or wait a minute, then choose Replace helper on PS5 again."))
                        }
                        if (e.code !in setOf("route", "locked", "helper")) throw e
                    }
                }
                if (!stopped) {
                    val pid = health.optInt("pid", -1)
                    val manager = PayloadLoader.PayloadManager(host, mPort)
                    try {
                        manager.probe()
                    } catch (_: PayloadLoader.UnavailableException) {
                        throw FlowException("replace_manual", tr("Payload Manager is not answering, so Orbit Play can't stop the running helper. {how}", "how" to tr(PayloadLoader.STOP_BY_HAND)))
                    }
                    if (pid <= 1) {
                        throw FlowException("replace_manual", tr("The running helper did not say which process it is. {how}", "how" to tr(PayloadLoader.STOP_BY_HAND)))
                    }
                    manager.stop(pid)
                }
                record("replace", if (stopped) "quit" else "payload-manager")
                val deadline = System.currentTimeMillis() + 10_000L
                while (true) {
                    checkCancel()
                    try {
                        probe.request("GET", "/v1/health")
                    } catch (e: FlowException) {
                        if (e.code == "unreachable") break
                        throw e
                    }
                    if (System.currentTimeMillis() >= deadline) {
                        throw FlowException("replace_manual", tr("The old helper is still running. {how}", "how" to tr(PayloadLoader.STOP_BY_HAND)))
                    }
                    Thread.sleep(500)
                }
            }

            // Now upload and start the bundled helper
            val elf = PayloadLoader.bundledHelper(appContext)
            synchronized(lock) { currentMessage = tr("Sending the Orbit Play helper to your PS5…") }
            publishState()
            PayloadLoader.startHelper(host, elf, mPort, lPort)
            val deadline = System.currentTimeMillis() + 20_000L
            while (true) {
                checkCancel()
                try {
                    probe.request("GET", "/v1/health")
                    break
                } catch (e: FlowException) {
                    if (e.code != "unreachable") throw e
                    if (System.currentTimeMillis() >= deadline) {
                        throw FlowException("launch_timeout", tr("The helper was sent but has not answered yet. Check the PS5 for a message, then choose Find console."))
                    }
                }
                Thread.sleep(500)
            }
            saved.put("loader", JSONObject().put("manager_port", mPort).put("loader_port", lPort))
            save()
            findInternal(host)
        }
    }

    fun trustCode(code: String) {
        runBusy("trust") {
            checkHelperVersion()
            val h = helper!!
            h.unlock(code.trim())
            val remembered = rememberTrust()
            refreshInternal()
            if (!remembered) {
                synchronized(lock) {
                    currentMessage = tr("This PS5 could not save this computer, so it will ask for its code again after its helper restarts.")
                }
            }
        }
    }

    private fun rememberTrust(): Boolean {
        val h = helper ?: return false
        if (h.host == LINK_PLACEHOLDER) return false
        val homeKey = try {
            h.request("POST", "/v1/trust/key").optString("key", "")
        } catch (e: FlowException) {
            record("trust_key", "failed", code = e.code)
            ""
        }
        val validHome = KEY_REGEX.matches(homeKey)
        selectConsole(h.host)
        if (validHome) {
            saved.put("token", homeKey)
            if (route != "away") h.token = homeKey
        }
        val linkSaved = savedLink(h.host)
        if (linkSaved != null) {
            val awayKey = try {
                h.link("POST", "key").optString("key", "")
            } catch (_: FlowException) {
                ""
            }
            if (KEY_REGEX.matches(awayKey)) {
                saved.optJSONObject("link")?.put("token", awayKey)
            } else {
                record("link_key", "failed")
            }
        }
        save()
        return validHome
    }

    // ---- Account setup & recovery ----

    fun reviewPreparation(kind: String) {
        runBusy("review") {
            checkHelperVersion()
            val h = helper!!
            if (protocolVersion < 2) {
                throw FlowException("protocol", tr("Run the updated PS5 helper to set up Remote Play."))
            }
            if (kind !in setOf("prepare", "restore")) {
                throw FlowException("action", tr("Invalid preparation action."))
            }
            if (kind == "prepare" && !setupAvailable) {
                throw FlowException("setup_unavailable", tr("This PS5 helper does not offer account setup. No setup changes were made."))
            }
            val st = h.request("GET", "/v1/status")
            val res = h.request("GET", "/v1/$kind")
            val proof = res.optString("proof", "")
            if (identityOf(res) != identityOf(st) || proof.length != 64 || proof.any { it !in '0'..'9' && it !in 'a'..'f' }) {
                throw FlowException("protocol", tr("The setup review is invalid. Find the console again."))
            }
            val p = PreparationPreview(
                kind = kind,
                proof = proof,
                identity = identityOf(st),
                newIdentity = res.optBoolean("new_identity", false),
                recovering = res.optBoolean("recovering", false)
            )
            synchronized(lock) {
                preview = p
                currentUser = st.optString("user", "Local user").take(64)
            }
        }
    }

    fun applyPreparation(kind: String, confirmed: Boolean) {
        runBusy(kind) {
            val p = synchronized(lock) {
                val tmp = preview
                preview = null
                tmp
            }
            if (p == null || p.kind != kind || !confirmed) {
                throw FlowException("review_required", tr("Review the selected user and confirm before making changes."))
            }
            checkHelperVersion()
            val h = helper!!
            if (kind == "prepare" && !setupAvailable) {
                throw FlowException("setup_unavailable", tr("This PS5 helper does not offer account setup. No setup changes were made."))
            }
            if (identityOf(h.request("GET", "/v1/status")) != p.identity) {
                throw FlowException("user_changed", tr("The PS5 profile changed. Review setup again."))
            }
            h.request("POST", "/v1/$kind", proof = p.proof)
            try {
                refreshInternal()
            } catch (e: FlowException) {
                if (kind != "restore" || e.code !in setOf("activation_required", "remote_play_disabled")) throw e
                handleFlowError(e)
            }
            synchronized(lock) {
                currentError = null
                currentMessage = if (kind == "prepare") {
                    if (firmware in TESTED_FIRMWARE) {
                        tr("Local setup saved. Choose Pair locally.")
                    } else {
                        tr("Local setup saved. Restart your PS5, run the helper again, then pair.")
                    }
                } else {
                    tr("Backup restored. Restart your PS5 and run the helper again. Any assigned account ID was retained to protect newer saves.")
                }
            }
        }
    }

    fun clearPreparationPreview() {
        synchronized(lock) { preview = null }
        publishState()
    }

    // ---- Pairing (Orbit Play Helper + native Chiaki Regist) ----

    fun pairWithHelper() {
        runBusy("pair") {
            val h = helper
            val st = statusJson
            if (h == null || st == null) {
                throw FlowException("state", tr("Find and trust the console first."))
            }
            val before = identityOf(st)
            if (refreshInternal() != before) {
                throw FlowException("user_changed", tr("The active PS5 user changed. Check the user shown, then pair again."))
            }
            synchronized(lock) { currentStage = OrbitStage.PAIRING }
            publishState()

            var started = false
            try {
                checkCancel()
                val proof = sessionReview(before)
                noteLiveRepair("pair", h.request("POST", "/v1/pair", proof = proof))
                started = true

                val deadline = System.currentTimeMillis() + 20_000L
                var pairObj: JSONObject
                while (true) {
                    checkCancel()
                    pairObj = h.request("GET", "/v1/pair")
                    val state = pairObj.optString("state", "")
                    if (state == "ready") break
                    if (state != "preparing") {
                        throw FlowException("expired", tr("The console pairing request ended before registration. Start a new pairing request."))
                    }
                    if (System.currentTimeMillis() >= deadline) {
                        throw FlowException("native_timeout", tr("The PS5 pairing API did not respond. Restart the helper before retrying."))
                    }
                    Thread.sleep(250)
                }

                if (identityOf(pairObj) != before) {
                    throw FlowException("user_changed", tr("The active PS5 user changed during pairing. Find the console again."))
                }
                val pin = pairObj.optString("pin", "")
                if (pin.length != 8 || pin.any { !it.isDigit() }) {
                    throw FlowException("protocol", tr("The helper returned an invalid pairing response."))
                }
                val accountIdBytes = Base64.decode(pairObj.getString("account_id"), Base64.DEFAULT)
                val targetHost = if (route == "away") "127.0.0.1" else h.host
                val regHost = nativeRegister(targetHost, Target.PS5_1, accountIdBytes, null, pin.toInt(), broadcast = false)
                checkCancel()
                if (identityOf(h.request("GET", "/v1/status")) != before) {
                    throw FlowException("user_changed", tr("The active user changed. Pair again with the intended user."))
                }

                val savedReg = SavedRegistration(
                    targetValue = regHost.target.value,
                    host = h.host,
                    nickname = regHost.serverNickname.ifEmpty { "PS5" },
                    registKeyBase64 = Base64.encodeToString(regHost.rpRegistKey, Base64.NO_WRAP),
                    morningHex = regHost.rpKey.joinToString("") { "%02x".format(it) },
                    serverMacHex = regHost.serverMac.joinToString("") { "%02x".format(it) },
                    rpKeyHex = regHost.rpKey.joinToString("") { "%02x".format(it) }
                )
                val regJson = store.regToJson(savedReg)
                val regs = saved.optJSONObject("registrations") ?: JSONObject()
                regs.put("${h.host}:$before", regJson)
                saved.put("registration", regJson)
                saved.put("registrations", regs)
                if (savedReg.serverMacHex.isNotEmpty()) {
                    saved.put("mac_hex", savedReg.serverMacHex)
                }
                save()
                synchronized(lock) {
                    currentStage = OrbitStage.READY
                    currentMessage = if (route == "away") {
                        tr("Paired through Orbit Link. Your PS5 is ready.")
                    } else {
                        tr("Paired locally. Your PS5 is ready.")
                    }
                }
            } catch (e: FlowException) {
                if (started && e.code in setOf("pair_failed", "pair_rejected", "pair_timeout", "native_error")) {
                    capturePairFailure(e)
                }
                throw e
            } finally {
                if (started && protocolVersion >= 2) {
                    try {
                        h.request("POST", "/v1/cancel")
                    } catch (_: Exception) {
                    }
                }
            }
        }
    }

    /** Standard Chiaki-ng manual pairing (works on PS4 and non-jailbroken PS5 too). */
    fun pairManualChiaki(
        hostInput: String,
        target: Target,
        pin: Int,
        psnAccountIdBase64: String?,
        psnOnlineId: String?,
        broadcast: Boolean
    ) {
        runBusy("pair_manual") {
            val host = hostInput.trim()
            if (host.isEmpty()) throw FlowException("address", tr("Enter your PS5’s local IPv4 address, as shown in its network settings."))
            val accountBytes = if (!psnAccountIdBase64.isNullOrBlank()) {
                val decoded = try {
                    Base64.decode(psnAccountIdBase64.trim(), Base64.DEFAULT)
                } catch (_: Exception) {
                    throw FlowException("pair_failed", tr("Invalid Account ID (expected 8-byte Base64)"))
                }
                if (decoded.size != 8) throw FlowException("pair_failed", tr("Account ID must decode to 8 bytes"))
                decoded
            } else null

            val regHost = nativeRegister(host, target, accountBytes, psnOnlineId, pin, broadcast)
            val savedReg = SavedRegistration(
                targetValue = regHost.target.value,
                host = host,
                nickname = regHost.serverNickname.ifEmpty { if (target.isPS5) "PS5" else "PS4" },
                registKeyBase64 = Base64.encodeToString(regHost.rpRegistKey, Base64.NO_WRAP),
                morningHex = regHost.rpKey.joinToString("") { "%02x".format(it) },
                serverMacHex = regHost.serverMac.joinToString("") { "%02x".format(it) },
                rpKeyHex = regHost.rpKey.joinToString("") { "%02x".format(it) }
            )
            selectConsole(host)
            val identityKey = "chiaki_${target.value}_${savedReg.serverMacHex.ifEmpty { host }}"
            val regJson = store.regToJson(savedReg)
            val regs = saved.optJSONObject("registrations") ?: JSONObject()
            regs.put("$host:$identityKey", regJson)
            saved.put("host", host)
            saved.put("identity", identityKey)
            saved.put("manual_chiaki", true)
            saved.put("mac_hex", savedReg.serverMacHex)
            saved.put("registration", regJson)
            saved.put("registrations", regs)
            save()
            synchronized(lock) {
                currentUser = savedReg.nickname
                currentStage = OrbitStage.READY
                currentMessage = tr("Paired locally. Your PS5 is ready.")
            }
        }
    }

    private fun nativeRegister(
        host: String,
        target: Target,
        accountId: ByteArray?,
        psnOnlineId: String?,
        pin: Int,
        broadcast: Boolean
    ): RegistHost {
        val latch = CountDownLatch(1)
        val eventRef = AtomicReference<RegistEvent>()
        val httpStatus = AtomicReference<Int?>(null)
        val appReason = AtomicReference<Int?>(null)

        val log = ChiakiLog(ChiakiLog.Level.ALL.value) { _, text ->
            Regex("Regist received HTTP code ([1-5][0-9]{2})").matchEntire(text)?.let {
                httpStatus.set(it.groupValues[1].toIntOrNull())
            }
            Regex("Reported Application Reason: (0x[0-9a-fA-F]{1,8}) \\(.*\\)").matchEntire(text)?.let {
                appReason.set(it.groupValues[1].removePrefix("0x").toLongOrNull(16)?.toInt())
            }
        }

        val regist = Regist(
            RegistInfo(target, host, broadcast, psnOnlineId, accountId, pin),
            log
        ) { ev ->
            eventRef.set(ev)
            latch.countDown()
        }

        try {
            val deadline = System.currentTimeMillis() + 35_000L
            while (System.currentTimeMillis() < deadline) {
                if (cancelFlag.get()) {
                    regist.stop()
                    throw FlowException("cancelled", tr("Stopped. Ready to try again."))
                }
                if (latch.await(200, TimeUnit.MILLISECONDS)) break
            }
            val ev = eventRef.get()
            when (ev) {
                is RegistEventSuccess -> return ev.host
                is RegistEventCanceled -> throw FlowException("cancelled", tr("Stopped. Ready to try again."))
                null -> {
                    regist.stop()
                    throw FlowException("pair_timeout", tr("Registration timed out. Keep the same user logged in, then try again."))
                }
                is RegistEventFailed -> {
                    val code = httpStatus.get()
                    val reason = appReason.get()
                    if (code != null) record("engine_pair_http", "rejected", nativeCode = code)
                    if (reason != null) record("engine_pair_reason", "rejected", nativeCode = reason)
                    if (code == 403) {
                        throw FlowException("pair_rejected", tr("The PS5 rejected pairing. {hint}", "hint" to rejectionHint(reason)))
                    }
                    throw FlowException("pair_failed", tr("Pairing did not finish. Keep the selected PS5 profile logged in and try again."))
                }
            }
        } finally {
            regist.dispose()
        }
    }

    private fun capturePairFailure(e: FlowException) {
        val h = helper ?: return
        val deadline = System.currentTimeMillis() + 1200L
        while (protocolVersion >= 2 && !cancelFlag.get()) {
            try {
                val diag = h.request("GET", "/v1/diagnostics")
                val native = diag.optInt("native_code", 0)
                if (native != 0) {
                    e.nativeCode = native
                    record("helper_pair", "failed", nativeCode = native)
                    return
                }
                if (diag.optInt("pair_state", 0) != 2 || System.currentTimeMillis() >= deadline) return
            } catch (_: Exception) {
                return
            }
            Thread.sleep(100)
        }
    }

    private fun rejectionHint(reason: Int?): String {
        if (reason == 0x80108b03.toInt()) {
            return tr("Under Settings → System → Remote Play, turn on Enable Remote Play, then pair.")
        }
        if (firmware !in TESTED_FIRMWARE || liveRepair == false) {
            return tr("Orbit Play could not prepare the live connection for this profile. Restart the PS5, run the helper again and retry. Export diagnostics from Console setup → Profile & connection options if it still fails.")
        }
        return tr("Check Remote Play availability for this profile. Export diagnostics from Console setup → Profile & connection options before retrying.")
    }

    private fun noteLiveRepair(op: String, result: JSONObject) {
        if (result.has("live_repair")) {
            val repaired = result.optBoolean("live_repair", false)
            liveRepair = repaired
            val partly = repaired && result.optString("live_mode") == "permission"
            record("helper_live_$op", if (partly) "permission" else if (repaired) "repaired" else "skipped")
        }
    }

    private fun sessionReview(expectedIdentity: String): String {
        val h = helper!!
        val deadline = System.currentTimeMillis() + 20_000L
        var review: JSONObject
        while (true) {
            checkCancel()
            try {
                review = h.request("GET", "/v1/session")
                break
            } catch (e: FlowException) {
                if ((e.code != "busy" && e.code != "link_busy") || System.currentTimeMillis() >= deadline) throw e
            }
            Thread.sleep(250)
        }
        val proof = review.optString("proof", "")
        if (identityOf(review) != expectedIdentity) {
            throw FlowException("user_changed", tr("The PS5 profile changed. Check the user shown before continuing."))
        }
        if (proof.length != 64 || proof.any { it !in '0'..'9' && it !in 'a'..'f' }) {
            throw FlowException("protocol", tr("The helper returned an invalid connection review."))
        }
        return proof
    }

    // ---- Session lease & streaming preparation ----

    fun prepareStreamBeforeLaunch(): Pair<SavedRegistration, String?> {
        try {
            val reg = store.regFromJson(saved.optJSONObject("registration"))
                ?: throw FlowException("state", tr("Pair this console first."))
            val isManual = saved.optBoolean("manual_chiaki", false)
            if (isManual) {
                record("launch_prepare", "ok")
                return reg to null
            }

            val expectedIdentity = saved.optString("identity", "")
            if (expectedIdentity.isEmpty()) {
                throw FlowException("state", tr("Pair this console first."))
            }

            cancelFlag.set(false)
            synchronized(lock) { currentError = null }

            val needsFind = helper == null || statusJson == null || route == null
            val liveIdentity = if (needsFind) {
                findInternal(reg.host)
                saved.optString("identity", "")
            } else {
                try {
                    refreshInternal()
                } catch (e: FlowException) {
                    if (e.code != "unreachable" && e.code != "busy") throw e
                    findInternal(reg.host)
                    saved.optString("identity", "")
                }
            }

            if (liveIdentity != expectedIdentity) {
                throw FlowException("user_changed", tr("The active user changed. Check the user shown before playing."))
            }

            val h = helper ?: throw FlowException("state", tr("Find the console first."))
            h.timeoutMs = 6000
            val updatedReg = store.regFromJson(saved.optJSONObject("registration")) ?: reg
            if (sessionProof != null) {
                releaseSessionLease()
            } else {
                val staleProof = saved.optString("active_session_proof", "")
                val staleHost = saved.optString("active_session_host", "")
                if (staleProof.isNotEmpty() && staleHost == updatedReg.host) {
                    try {
                        h.request("POST", "/v1/session/end", proof = staleProof)
                    } catch (_: FlowException) {
                    }
                }
                if (saved.has("active_session_proof") || saved.has("active_session_host")) {
                    saved.remove("active_session_proof")
                    saved.remove("active_session_host")
                    save()
                }
            }

            var result: JSONObject
            var proof = sessionReview(expectedIdentity)
            val deadline = System.currentTimeMillis() + 20_000L
            var refreshedReview = false
            while (true) {
                checkCancel()
                try {
                    result = h.request("POST", "/v1/session", proof = proof)
                    break
                } catch (e: FlowException) {
                    if ((e.code == "review_required" || e.code == "session_expired") && !refreshedReview) {
                        refreshedReview = true
                        proof = sessionReview(expectedIdentity)
                        continue
                    }
                    if ((e.code == "busy" || e.code == "link_busy") && System.currentTimeMillis() < deadline) {
                        Thread.sleep(250)
                        continue
                    }
                    throw e
                }
            }
            sessionProof = proof
            saved.put("active_session_proof", proof)
            saved.put("active_session_host", updatedReg.host)
            save()
            val sessionResult = result
            if (sessionResult.optString("state") != "active") {
                throw FlowException("protocol", tr("The helper did not confirm the live connection."))
            }
            noteLiveRepair("session", sessionResult)
            sessionRenewAtMs = System.currentTimeMillis() + 10_000L
            val targetHost = if (route == "away") "127.0.0.1" else updatedReg.host
            val adjustedReg = updatedReg.copy(host = targetHost)
            val title = chosenGame().takeIf { g -> g.isNotEmpty() && games.orEmpty().any { it.id == g } }
            record("launch_prepare", "ok")
            return adjustedReg to title
        } catch (e: FlowException) {
            record("launch_prepare", if (e.code == "cancelled") "stopped" else "failed", code = e.code)
            synchronized(lock) {
                if (e.code != "cancelled") {
                    currentError = e.message
                    currentMessage = e.message
                }
                if (store.regFromJson(saved.optJSONObject("registration")) != null && currentStage == OrbitStage.FIND) {
                    currentStage = OrbitStage.READY
                }
            }
            publishState()
            throw e
        }
    }

    fun renewSessionLeaseIfNeeded() {
        val proof = sessionProof ?: return
        val h = helper ?: return
        if (System.currentTimeMillis() >= sessionRenewAtMs) {
            val result = h.request("POST", "/v1/session", proof = proof)
            if (result.optString("state") != "active") {
                throw FlowException("session_expired", tr("The PS5 connection ended. Find the console again."))
            }
            sessionRenewAtMs = System.currentTimeMillis() + 10_000L
        }
    }

    fun launchPendingGame(titleId: String) {
        val proof = sessionProof ?: return
        val h = helper ?: return
        try {
            h.request("POST", "/v1/games/$titleId/launch", proof = proof)
            record("game", "started")
        } catch (e: FlowException) {
            record("game", "failed", code = e.code)
        }
    }

    fun releaseSessionLease() {
        val proof = sessionProof
        val h = helper
        sessionProof = null
        if (saved.has("active_session_proof") || saved.has("active_session_host")) {
            saved.remove("active_session_proof")
            saved.remove("active_session_host")
            save()
        }
        if (proof == null || h == null) return
        try {
            h.request("POST", "/v1/session/end", proof = proof)
        } catch (_: FlowException) {
        }
    }

    fun requestPs5PowerOff(): Boolean {
        val h = helper ?: return false
        return try {
            h.request("POST", "/v1/power/off")
            record("power_off", "asked")
            changeConsoleInternal()
            synchronized(lock) { currentMessage = tr("Stream ended. Your PS5 is turning off.") }
            publishState()
            true
        } catch (e: FlowException) {
            record("power_off", "failed", code = e.code)
            false
        }
    }

    fun sendWakeupToSelected() {
        val reg = store.regFromJson(saved.optJSONObject("registration")) ?: return
        discoveryManager.sendWakeup(reg.host, reg.registKeyBase64, reg.isPs5)
    }

    // ---- Orbit Link (Play away from home) ----

    private fun anyLink(): SavedLink? {
        val obj = saved.optJSONObject("link") ?: return null
        val key = obj.optString("key", "")
        val host = obj.optString("host", "")
        val token = obj.optString("token", "")
        if (!LINK_KEY_REGEX.matches(key) || host.isEmpty()) return null
        return SavedLink(host, key, token)
    }

    private fun savedLink(host: String? = null): SavedLink? {
        val cfg = anyLink() ?: return null
        val target = host ?: saved.optString("host", "")
        return if (cfg.host == target) cfg else null
    }

    private fun startLinkAndWatch() {
        linkManager.start()
        if (linkWatcherJob?.isActive != true) {
            linkWatcherJob = scope.launch {
                while (isActive && linkManager.isRunning()) {
                    val cfg = savedLink()
                    linkPeer = if (cfg != null) {
                        try {
                            linkManager.findPeer(linkManager.status(), cfg.key)
                        } catch (_: Exception) {
                            null
                        }
                    } else null
                    publishState()
                    delay(2000L)
                }
                linkPeer = null
                publishState()
            }
        }
    }

    private fun findAway(host: String) {
        val cfg = savedLink(host) ?: throw FlowException("unreachable", tr("The PS5 is not answering through Orbit Link."))
        synchronized(lock) { currentMessage = tr("Not on your home network. Connecting through Orbit Link…") }
        publishState()
        startLinkAndWatch()
        linkManager.reachPeer(cfg.key, onMessage = { msg ->
            synchronized(lock) { currentMessage = msg }
            publishState()
        }, checkCancel = { checkCancel() })
        linkManager.ensureRemotePlayForwards(cfg.key) { checkCancel() }

        val h = helper!!
        h.timeoutMs = 6000
        h.via = "127.0.0.1" to HelperProtocol.PORT
        if (cfg.token.isNotEmpty()) h.token = cfg.token
        route = "away"
        for (attempt in 0 until 12) {
            checkCancel()
            try {
                refreshInternal()
                return
            } catch (e: FlowException) {
                if ((e.code != "unreachable" && e.code != "busy" && e.code != "link_busy") || attempt == 11) throw e
            }
            Thread.sleep(1000)
        }
    }

    fun linkSetup(serverInput: String, codeInput: String) {
        runBusy("link_setup") {
            val h = helper
            if (h == null || statusJson == null) throw FlowException("state", tr("Find and trust the console first."))
            if (route != "home") throw FlowException("link_home", tr("Set up play away from home while this computer is on the same network as the PS5."))
            checkHelperVersion()
            if (!linkAvailable) throw FlowException("route", tr("This PS5 helper does not include play away from home. Update the helper on your PS5."))

            val server = serverInput.trim()
            if (server.length > 159) throw FlowException("link_field", tr("Check the Orbit Link server address."))
            val code = codeInput.trim()
            if (code.isNotEmpty() && !Regex("[A-Za-z0-9-]{4,31}").matches(code)) {
                throw FlowException("link_field", tr("Enter the code from your Orbit Link server as shown, such as ABCD-EFGH."))
            }
            if (server.isNotEmpty() && !Regex("https?://[A-Za-z0-9.:\\[\\]-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?").matches(server)) {
                throw FlowException("link_field", tr("Enter the server as https://, followed by its name."))
            }

            synchronized(lock) { currentMessage = tr("Setting up play away from home on your PS5…") }
            publishState()

            var console = h.link("GET")
            if (!console.optBoolean("configured", false)) {
                h.link("POST", "setup", mapOf("server" to server, "network" to "Home", "code" to code))
                console = h.link("GET")
            }
            val device = console.optJSONObject("device") ?: JSONObject()
            val key = device.optString("key", "")
            val netServer = device.optString("server", "")
            if (!LINK_KEY_REGEX.matches(key) || netServer.isEmpty() || netServer.length > 200) {
                throw FlowException("protocol", tr("The helper returned an invalid Orbit Link setup."))
            }
            checkCancel()
            synchronized(lock) { currentMessage = tr("Adding this computer…") }
            publishState()
            startLinkAndWatch()

            var st = linkManager.status()
            if (st.optBoolean("configured", false) && linkManager.findPeer(st, key) == null) {
                linkManager.act("leave")
                st = linkManager.status()
            }
            if (!st.optBoolean("configured", false)) {
                val invite = h.link("POST", "invite")
                val inviteCode = invite.optString("code", "")
                if (!Regex("[A-Za-z0-9-]{4,32}").matches(inviteCode)) {
                    throw FlowException("protocol", tr("The helper returned an invalid Orbit Link code."))
                }
                if (linkManager.act("setup", mapOf("server" to netServer, "code" to inviteCode)) == null) {
                    throw FlowException("link_join", tr("This computer could not join the PS5’s Orbit Link network. Check its internet connection."))
                }
            }
            val deadline = System.currentTimeMillis() + 10_000L
            while (linkManager.findPeer(linkManager.status(), key) == null) {
                checkCancel()
                if (System.currentTimeMillis() >= deadline) {
                    throw FlowException("link_join", tr("This computer joined Orbit Link but does not see the PS5 yet. Try again."))
                }
                Thread.sleep(300)
            }
            linkManager.ensureRemotePlayForwards(key) { checkCancel() }
            val awayKey = h.link("POST", "key").optString("key", "")
            if (!KEY_REGEX.matches(awayKey)) {
                throw FlowException("protocol", tr("The helper returned an invalid key for play away from home."))
            }
            saved.put("link", JSONObject().put("host", h.host).put("key", key).put("token", awayKey))
            save()
            synchronized(lock) {
                currentMessage = tr("Play away from home is on. Away from home, keep the PS5 on with the helper running, then choose Start playing.")
            }
        }
    }

    fun linkJoinAnywhere(awayCodeInput: String, trustCodeInput: String, serverInput: String) {
        runBusy("link_join") {
            val code = awayCodeInput.trim()
            val trust = trustCodeInput.trim()
            val server = serverInput.trim().ifEmpty { OrbitLinkManager.PUBLIC_SERVER }
            if (!Regex("[A-Za-z0-9-]{4,31}").matches(code)) {
                throw FlowException("link_field", tr("Enter the away code shown on your PS5, such as ABCD-EFGH."))
            }
            if (!Regex("[0-9]{6}").matches(trust)) {
                throw FlowException("code", tr("Enter the six-digit trust code shown on your PS5."))
            }
            if (server.length > 159 || !Regex("https?://[A-Za-z0-9.:\\[\\]-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?").matches(server)) {
                throw FlowException("link_field", tr("Enter the server as https://, followed by its name."))
            }

            synchronized(lock) {
                currentStage = OrbitStage.FIND
                currentUser = null
                preview = null
                currentMessage = tr("Joining your PS5’s Orbit Link network…")
            }
            publishState()

            startLinkAndWatch()
            if (linkManager.status().optBoolean("configured", false)) {
                linkManager.act("leave")
            }
            if (linkManager.act("setup", mapOf("server" to server, "code" to code)) == null) {
                throw FlowException("link_join", tr("That away code didn’t work. Each code works once, for 30 minutes: get a new one on the PS5’s Orbit Play page."))
            }
            val deadline = System.currentTimeMillis() + 15_000L
            var key: String
            while (true) {
                checkCancel()
                val ps5Peer = linkManager.firstPs5Peer(linkManager.status())
                val k = ps5Peer?.optString("key", "").orEmpty()
                if (LINK_KEY_REGEX.matches(k)) {
                    key = k
                    break
                }
                if (System.currentTimeMillis() >= deadline) {
                    throw FlowException("link_join", tr("This computer joined Orbit Link but doesn’t see a PS5 there yet. Try again."))
                }
                Thread.sleep(300)
            }

            synchronized(lock) { currentMessage = tr("Connecting to your PS5 through Orbit Link…") }
            publishState()
            linkManager.reachPeer(key, onMessage = { msg ->
                synchronized(lock) { currentMessage = msg }
                publishState()
            }, checkCancel = { checkCancel() })

            val h = HelperClient(LINK_PLACEHOLDER, "")
            h.via = "127.0.0.1" to HelperProtocol.PORT
            helper?.close()
        helper = h
            statusJson = null
            preview = null
            games = null
            route = "away"

            for (attempt in 0 until 6) {
                try {
                    checkHelperVersion()
                    break
                } catch (e: FlowException) {
                    if (e.code != "unreachable" || attempt == 5) throw e
                    Thread.sleep(500)
                }
            }
            h.unlock(trust)
            val console = h.link("GET")
            val devKey = console.optJSONObject("device")?.optString("key", "")
            if (devKey != key) {
                throw FlowException("protocol", tr("The helper answering through Orbit Link is not this network’s PS5."))
            }
            val candidates = console.optJSONArray("candidates")
            var homeHost: String? = null
            if (candidates != null) {
                for (i in 0 until candidates.length()) {
                    val addr = candidates.optString(i, "").substringBeforeLast(':')
                    if (HelperProtocol.isPrivateAddress(addr)) {
                        homeHost = addr
                        break
                    }
                }
            }
            if (homeHost == null) {
                throw FlowException("protocol", tr("The PS5 didn’t report its home network address."))
            }
            h.host = homeHost
            val awayKey = h.link("POST", "key").optString("key", "")
            if (!KEY_REGEX.matches(awayKey)) {
                throw FlowException("protocol", tr("The helper returned an invalid key for play away from home."))
            }
            val homeKey = try {
                h.request("POST", "/v1/trust/key").optString("key", "").takeIf { KEY_REGEX.matches(it) }
            } catch (_: Exception) {
                null
            }
            selectConsole(homeHost)
            saved.put("link", JSONObject().put("host", homeHost).put("key", key).put("token", awayKey))
            if (homeKey != null) saved.put("token", homeKey)
            save()
            synchronized(lock) {
                saved.put("host", homeHost)
                currentMessage = ""
            }
            refreshInternal()
        }
    }

    fun linkOff() {
        runBusy("link_off") {
            var consoleLeft = false
            val h = helper
            if (h != null && route == "home" && linkAvailable) {
                try {
                    h.link("POST", "leave")
                    consoleLeft = true
                } catch (_: Exception) {
                }
            }
            try {
                if (savedLink() != null || linkManager.isRunning()) {
                    linkManager.start()
                    linkManager.act("leave")
                }
            } catch (_: Exception) {
                record("link_leave", "failed")
            }
            linkManager.stop()
            saved.remove("link")
            save()
            synchronized(lock) {
                currentMessage = if (consoleLeft || route != "away") {
                    tr("Play away from home is off.")
                } else {
                    tr("Play away from home is off on this computer. At home, turn it off again to remove it from the PS5.")
                }
            }
            if (route == "away") {
                changeConsoleInternal()
            }
        }
    }

    // ---- Games & Autoload ----

    private fun loaderPorts(): Pair<Int, Int> {
        val obj = saved.optJSONObject("loader") ?: return PayloadLoader.MANAGER_PORT to PayloadLoader.LOADER_PORT
        val m = obj.optInt("manager_port", PayloadLoader.MANAGER_PORT).takeIf { it in 1..65535 } ?: PayloadLoader.MANAGER_PORT
        val l = obj.optInt("loader_port", PayloadLoader.LOADER_PORT).takeIf { it in 1..65535 } ?: PayloadLoader.LOADER_PORT
        return m to l
    }

    private fun autostartStateFor(host: String): String? {
        if (host.isEmpty()) return null
        val st = saved.optJSONObject("autostart")?.optString(host, "")
        return st?.takeIf { it in setOf("on", "listed", "off") }
    }

    fun setAutostart(hostInput: String, managerPortStr: String?, enabled: Boolean) {
        runBusy("autostart") {
            val host = HelperProtocol.lanAddress(hostInput.ifEmpty { saved.optString("host", "") })
            val mPort = PayloadLoader.portNumber(managerPortStr, loaderPorts().first)
            val data = if (enabled) PayloadLoader.bundledHelper(appContext) else null
            synchronized(lock) { currentMessage = tr("Asking Payload Manager on your PS5…") }
            publishState()

            val state = PayloadLoader.PayloadManager(host, mPort).setAutostart(enabled, data)
            val states = saved.optJSONObject("autostart") ?: JSONObject()
            states.put(host, state)
            saved.put("autostart", states)
            saved.put("loader", JSONObject().put("manager_port", mPort).put("loader_port", loaderPorts().second))
            save()
            synchronized(lock) {
                currentMessage = when (state) {
                    "on" -> tr("Auto-start is on. Payload Manager starts the Orbit Play helper each time the jailbreak loads it.")
                    "listed" -> tr("The Orbit Play helper is on Payload Manager’s Autoload list, but Autoload is turned off there. Turn Autoload on in Payload Manager on the PS5.")
                    else -> tr("Auto-start is off. After a PS5 restart, choose Start helper on PS5.")
                }
            }
        }
    }

    private fun loadGames() {
        val h = helper ?: return
        val listed = try {
            h.request("GET", "/v1/games", limit = 400000).optJSONArray("games")
        } catch (e: FlowException) {
            record("games", "failed", code = e.code)
            null
        }
        val out = mutableListOf<InstalledGame>()
        val seen = HashSet<String>()
        if (listed != null) {
            for (i in 0 until listed.length()) {
                val g = listed.optJSONObject(i) ?: continue
                val id = g.optString("id", "")
                if (!TITLE_REGEX.matches(id) || id in seen || out.size >= 300) continue
                seen.add(id)
                val name = g.optString("name", "").trim().replace(Regex("\\s+"), " ").take(128).ifEmpty { id }
                val plat = g.optString("platform", "").takeIf { it == "ps5" || it == "ps4" } ?: ""
                out.add(InstalledGame(id, name, plat))
            }
        }
        out.sortWith(compareBy({ it.name.lowercase() }, { it.id }))
        games = out
    }

    private fun chosenGame(): String {
        val g = saved.optString("game", "")
        return if (TITLE_REGEX.matches(g)) g else ""
    }

    fun selectGame(titleId: String) {
        synchronized(lock) {
            if (titleId.isEmpty()) {
                saved.remove("game")
            } else {
                saved.put("game", titleId)
            }
            save()
        }
        publishState()
    }

    // ---- Settings, Language, Passcode, Diagnostics, Updates ----

    fun updateSettings(newSettings: PlaybackSettings) {
        synchronized(lock) {
            preferences = newSettings
            saved.put("settings", store.settingsToJson(newSettings))
            save()
            currentMessage = tr("Saved for your next stream.")
        }
        publishState()
    }

    fun setLanguage(code: String?) {
        synchronized(lock) {
            val chosen = OrbitI18n.setLanguage(code)
            if (!code.isNullOrEmpty()) saved.put("language", chosen) else saved.remove("language")
            save()
            currentMessage = ""
        }
        publishState()
    }

    fun getCachedPasscode(): String? {
        val id = saved.optString("identity", "")
        return if (id.isNotEmpty()) passcodes[id] else null
    }

    fun cachePasscode(pin: String) {
        val id = saved.optString("identity", "")
        if (id.isNotEmpty()) passcodes[id] = pin
    }

    fun clearCachedPasscode() {
        val id = saved.optString("identity", "")
        if (id.isNotEmpty()) passcodes.remove(id)
    }

    fun setUpdateCheckEnabled(enabled: Boolean) {
        synchronized(lock) {
            val u = saved.optJSONObject("updates") ?: JSONObject()
            u.put("enabled", enabled)
            saved.put("updates", u)
            save()
            currentMessage = if (enabled) tr("Orbit Play checks for updates once a day.") else tr("Update checks are off.")
        }
        publishState()
        if (enabled) {
            scope.launch { checkUpdatesInternal(force = true) }
        }
    }

    private fun checkUpdatesInternal(force: Boolean = false) {
        val u = saved.optJSONObject("updates") ?: JSONObject()
        if (!u.optBoolean("enabled", true)) return
        val nowSec = System.currentTimeMillis() / 1000L
        val checked = u.optLong("checked", 0L)
        if (!force && checked > 0L && (nowSec - checked) in 0 until UPDATES_INTERVAL_SEC) return

        val conn = (URL("https://api.github.com/repos/saawant12/orbit-play-ps5/releases/latest").openConnection() as HttpURLConnection).apply {
            connectTimeout = 5000
            readTimeout = 5000
            setRequestProperty("Accept", "application/vnd.github+json")
        }
        try {
            if (conn.responseCode == 200) {
                val body = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                val tag = JSONObject(body).optString("tag_name", "").removePrefix("v")
                if (VERSION_REGEX.matches(tag)) {
                    synchronized(lock) {
                        saved.put("updates", JSONObject().put("enabled", true).put("checked", nowSec).put("latest", tag))
                        save()
                    }
                    record("update_check", if (isNewerVersion(tag, BuildConfig.VERSION_NAME)) "newer" else "current")
                    publishState()
                }
            }
        } catch (_: Exception) {
            record("update_check", "failed")
        } finally {
            conn.disconnect()
        }
    }

    private fun isNewerVersion(remote: String, local: String): Boolean {
        val rParts = remote.substringBefore('-').split('.').mapNotNull { it.toIntOrNull() }
        val lParts = local.substringBefore('-').split('.').mapNotNull { it.toIntOrNull() }
        for (i in 0 until maxOf(rParts.size, lParts.size)) {
            val rv = rParts.getOrElse(i) { 0 }
            val lv = lParts.getOrElse(i) { 0 }
            if (rv != lv) return rv > lv
        }
        return false
    }

    fun exportDiagnosticsFile(cacheDir: File): File {
        val helperLog = mutableListOf<String>()
        val h = helper
        if (h != null && statusJson != null && helperVersion == BuildConfig.VERSION_NAME) {
            try {
                val reader = HelperClient(h.host, h.token, via = h.via, timeoutMs = 3000)
                val logStr = reader.request("GET", "/v1/log", limit = 200000).optString("log", "")
                val lineRegex = Regex("\\[[0-9]{1,12}\\] [A-Za-z0-9 .,:;()_+-]{1,200}")
                val privRegex = Regex("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}|[A-Za-z0-9_+-]{33,}")
                logStr.split('\n')
                    .filter { lineRegex.matches(it) && !privRegex.containsMatchIn(it) }
                    .takeLast(600)
                    .forEach { helperLog.add(it) }
            } catch (_: Exception) {
            }
        }

        val diag = synchronized(lock) {
            JSONObject()
                .put("app", "Orbit Play Android")
                .put("version", BuildConfig.VERSION_NAME)
                .put("helper_protocol", protocolVersion)
                .put("helper_version", helperVersion ?: JSONObject.NULL)
                .put("firmware", firmware ?: JSONObject.NULL)
                .put("tested_firmware", JSONArray(TESTED_FIRMWARE.toList()))
                .put("settings", store.settingsToJson(preferences))
                .put("started_at", startedAtSec)
                .put("events", JSONArray(events.toList()))
                .put("earlier_events", JSONArray(earlierEvents))
                .put("helper_log", JSONArray(helperLog))
        }
        val outFile = File(cacheDir, "orbit-play-diagnostics.json")
        outFile.writeText(diag.toString(2), Charsets.UTF_8)
        return outFile
    }

    fun exportHelperElfFile(cacheDir: File): File {
        val data = PayloadLoader.bundledHelper(appContext)
        val outFile = File(cacheDir, PayloadLoader.NAME)
        outFile.writeBytes(data)
        return outFile
    }

    fun refreshActiveConsoleBlocking() {
        val host = saved.optString("host", "")
        if (host.isNotEmpty() && !saved.optBoolean("manual_chiaki", false)) {
            findInternal(host)
        }
    }
}
