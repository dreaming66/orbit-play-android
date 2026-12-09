package dev.orbitplay.android.ui

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import dev.orbitplay.android.OrbitPlayApp
import dev.orbitplay.android.R
import dev.orbitplay.android.data.StreamCodec
import dev.orbitplay.android.i18n.OrbitI18n
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.input.BluetoothControllerManager
import dev.orbitplay.android.input.DualSenseUsbManager
import dev.orbitplay.android.lib.ConnectInfo
import dev.orbitplay.android.lib.ConnectVideoProfile
import dev.orbitplay.android.protocol.FlowException
import dev.orbitplay.android.service.OrbitStage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : AppCompatActivity() {

    private val service by lazy { (application as OrbitPlayApp).service }
    private lateinit var usbDualSense: DualSenseUsbManager
    private lateinit var controllerManager: BluetoothControllerManager

    private lateinit var routePillView: TextView
    private lateinit var consoleStatusView: TextView
    private lateinit var stagePillView: TextView
    private lateinit var controllerStatusView: TextView
    private lateinit var streamProfileView: TextView
    private lateinit var hudPillView: TextView
    private lateinit var updateBannerView: TextView
    private lateinit var messageBannerView: TextView

    private lateinit var startPlayBtn: Button
    private lateinit var playbackSubView: TextView
    private lateinit var controlsSubView: TextView
    private lateinit var setupSubView: TextView
    private lateinit var settingsSubView: TextView
    private lateinit var helperExportBtn: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        service.uiState.value
        usbDualSense = DualSenseUsbManager(this)
        controllerManager = BluetoothControllerManager(this, usbDualSense)

        buildUi()
        observeState()
    }

    override fun onResume() {
        super.onResume()
        controllerManager.updateSettings(service.uiState.value.settings)
        controllerManager.start(enableMotionSensors = false)
    }

    override fun onPause() {
        super.onPause()
        controllerManager.stop()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        controllerManager.dispatchKeyEvent(event)
        return super.dispatchKeyEvent(event)
    }

    override fun dispatchGenericMotionEvent(ev: MotionEvent): Boolean {
        controllerManager.dispatchGenericMotionEvent(ev)
        return super.dispatchGenericMotionEvent(ev)
    }

    private fun buildUi() {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(UiHelper.BG)
        }

        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val sys = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            v.setPadding(sys.left, sys.top, sys.right, sys.bottom)
            insets
        }

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }

        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val h = UiHelper.dp(this@MainActivity, 18)
            val v = UiHelper.dp(this@MainActivity, 16)
            setPadding(h, v, h, v)
        }

        // ---- Header ----
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val mark = ImageView(this).apply {
            setImageResource(R.drawable.orbit_mark)
            val sz = UiHelper.dp(this@MainActivity, 42)
            layoutParams = LinearLayout.LayoutParams(sz, sz).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 12)
            }
        }
        val titleCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        titleCol.addView(UiHelper.titleText(this, "Orbit Play", 21f))
        titleCol.addView(
            UiHelper.bodyText(
                this,
                tr("PS5 & PS4 Remote Play • Orbit Link • DualSense"),
                muted = true,
                sizeSp = 11.5f
            )
        )
        routePillView = UiHelper.pillBadge(this, tr("LAN"))
        header.addView(mark)
        header.addView(titleCol)
        header.addView(routePillView)
        content.addView(header)

        content.addView(UiHelper.space(this, 10))

        updateBannerView = UiHelper.bodyText(this, "", muted = false, sizeSp = 12.5f).apply {
            setTextColor(UiHelper.AMBER)
            visibility = View.GONE
            setPadding(0, 0, 0, UiHelper.dp(this@MainActivity, 8))
        }
        content.addView(updateBannerView)

        // ---- Hero Console Card ----
        val heroCard = UiHelper.heroCardContainer(this)
        val heroTop = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        consoleStatusView = UiHelper.titleText(this, "", 17f).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 8)
            }
        }
        stagePillView = UiHelper.pillBadge(this, "")
        heroTop.addView(consoleStatusView)
        heroTop.addView(stagePillView)
        heroCard.addView(heroTop)

        messageBannerView = UiHelper.bodyText(this, "", muted = true, sizeSp = 13f).apply {
            setPadding(0, UiHelper.dp(this@MainActivity, 6), 0, UiHelper.dp(this@MainActivity, 10))
        }
        heroCard.addView(messageBannerView)

        controllerStatusView = UiHelper.bodyText(this, "", muted = true, sizeSp = 12.5f).apply {
            setPadding(0, 0, 0, UiHelper.dp(this@MainActivity, 10))
        }
        heroCard.addView(controllerStatusView)

        val profileStrip = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = getDrawable(R.drawable.bitpress_card)
            val pH = UiHelper.dp(this@MainActivity, 12)
            val pV = UiHelper.dp(this@MainActivity, 9)
            setPadding(pH, pV, pH, pV)
            isClickable = true
            isFocusable = true
            setOnClickListener { PlaybackDialog.show(this@MainActivity, service) }
        }
        streamProfileView = UiHelper.monoText(this, "", muted = false, sizeSp = 12f).apply {
            setTextColor(UiHelper.YELLOW)
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        hudPillView = UiHelper.pillBadge(this, "")
        profileStrip.addView(streamProfileView)
        profileStrip.addView(hudPillView)
        heroCard.addView(profileStrip)

        content.addView(heroCard)
        content.addView(UiHelper.space(this, 14))

        // ---- Primary CTA ----
        startPlayBtn = UiHelper.primaryButton(this, tr("Start playing")) {
            launchStream()
        }.apply {
            minHeight = UiHelper.dp(this@MainActivity, 54)
        }
        content.addView(startPlayBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        content.addView(UiHelper.space(this, 12))

        // ---- 2x2 Quick Action Grid ----
        val row1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val playbackTile = UiHelper.actionTileButton(
            this,
            tr("Playback"),
            subtitleViewOut = { playbackSubView = it }
        ) { PlaybackDialog.show(this, service) }.apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val controlsTile = UiHelper.actionTileButton(
            this,
            tr("Controls"),
            subtitleViewOut = { controlsSubView = it }
        ) { ControlsDialog.show(this, service, controllerManager, lifecycleScope) }.apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        row1.addView(playbackTile)
        row1.addView(UiHelper.space(this, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(this@MainActivity, 10), 1)
        })
        row1.addView(controlsTile)
        content.addView(row1)
        content.addView(UiHelper.space(this, 10))

        val row2 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val setupTile = UiHelper.actionTileButton(
            this,
            tr("Console setup"),
            subtitleViewOut = { setupSubView = it }
        ) { ConsoleSetupDialog.show(this, service, lifecycleScope) }.apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val settingsTile = UiHelper.actionTileButton(
            this,
            tr("Settings"),
            subtitleViewOut = { settingsSubView = it }
        ) { SettingsDialog.show(this, service) { recreate() } }.apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        row2.addView(setupTile)
        row2.addView(UiHelper.space(this, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(this@MainActivity, 10), 1)
        })
        row2.addView(settingsTile)
        content.addView(row2)

        content.addView(UiHelper.space(this, 14))

        helperExportBtn = UiHelper.secondaryButton(this, tr("Get PS5 helper (orbit-play.elf)")) {
            val file = service.exportHelperElfFile(cacheDir)
            ConsoleSetupDialog.shareGeneratedFile(this, file, "application/octet-stream")
        }
        content.addView(helperExportBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ))

        content.addView(UiHelper.space(this, 14))
        content.addView(
            UiHelper.bodyText(
                this,
                tr("Orbit Play Android v{version} • chiaki-ng Engine", "version" to service.uiState.value.version),
                muted = true,
                sizeSp = 11.5f
            ).apply { gravity = Gravity.CENTER_HORIZONTAL }
        )

        scroll.addView(content)
        root.addView(scroll)
        setContentView(root)
    }

    private fun observeState() {
        lifecycleScope.launch {
            service.uiState.collectLatest { st ->
                val reg = st.activeRegistration
                val targetHost = st.host.ifBlank { reg?.host.orEmpty() }

                if (st.linkInfo.online) {
                    val rtt = st.linkInfo.rttMs?.let { " ${it}ms" } ?: ""
                    UiHelper.updatePillBadge(
                        routePillView,
                        "${tr("Orbit Link")}$rtt",
                        UiHelper.OK,
                        Color.parseColor("#0F2D24"),
                        Color.parseColor("#10B981")
                    )
                } else if (targetHost.isNotBlank()) {
                    UiHelper.updatePillBadge(
                        routePillView,
                        tr("Home LAN"),
                        UiHelper.YELLOW,
                        Color.parseColor("#11263C"),
                        Color.parseColor("#0284C7")
                    )
                } else {
                    UiHelper.updatePillBadge(
                        routePillView,
                        tr("No host"),
                        UiHelper.MUTED,
                        Color.parseColor("#1E293B"),
                        UiHelper.LINE
                    )
                }

                if (reg != null) {
                    val user = st.user ?: reg.nickname
                    consoleStatusView.text = "$user @ $targetHost"
                    UiHelper.updatePillBadge(
                        stagePillView,
                        tr("Ready"),
                        UiHelper.OK,
                        Color.parseColor("#0F2D24"),
                        Color.parseColor("#10B981")
                    )
                } else if (st.host.isNotBlank()) {
                    consoleStatusView.text = st.host
                    UiHelper.updatePillBadge(
                        stagePillView,
                        UiHelper.stageLabel(st.stage),
                        UiHelper.AMBER,
                        Color.parseColor("#2B2112"),
                        Color.parseColor("#D97706")
                    )
                } else {
                    consoleStatusView.text = tr("No console configured yet")
                    UiHelper.updatePillBadge(
                        stagePillView,
                        UiHelper.stageLabel(st.stage),
                        UiHelper.MUTED,
                        Color.parseColor("#1E293B"),
                        UiHelper.LINE
                    )
                }

                val err = st.error
                if (!err.isNullOrBlank()) {
                    messageBannerView.setTextColor(UiHelper.ERROR)
                    messageBannerView.text = err
                } else {
                    messageBannerView.setTextColor(UiHelper.MUTED)
                    messageBannerView.text = st.message.ifBlank {
                        if (st.stage == OrbitStage.READY) tr("Press Start playing to connect.")
                        else tr("Open Console setup to find, pair, or wake your PS5 / PS4.")
                    }
                }

                val s = st.settings
                val codecName = when (s.codec) {
                    StreamCodec.H264 -> "H.264"
                    StreamCodec.HEVC -> "HEVC"
                    StreamCodec.HEVC_HDR -> "HEVC HDR"
                }
                val profileSummary = "${s.resolution}p • ${s.fps}fps • $codecName • ${s.bitrateKbps / 1000} Mbps"
                streamProfileView.text = profileSummary
                playbackSubView.text = profileSummary

                if (s.showHud) {
                    UiHelper.updatePillBadge(
                        hudPillView,
                        tr("HUD ON"),
                        UiHelper.OK,
                        Color.parseColor("#0F2D24"),
                        Color.parseColor("#10B981")
                    )
                } else {
                    UiHelper.updatePillBadge(
                        hudPillView,
                        tr("HUD OFF"),
                        UiHelper.MUTED,
                        Color.parseColor("#1E293B"),
                        UiHelper.LINE
                    )
                }

                setupSubView.text = targetHost.ifBlank { tr("Not paired") }
                val langLabel = OrbitI18n.LANGUAGES.firstOrNull { it.code == st.languageCode }?.displayName ?: st.languageCode
                settingsSubView.text = "${if (s.showHud) tr("HUD ON") else tr("HUD OFF")} • $langLabel"

                if (!st.availableUpdateVersion.isNullOrBlank()) {
                    updateBannerView.text = "${tr("New version available")}: v${st.availableUpdateVersion}"
                    updateBannerView.visibility = View.VISIBLE
                } else {
                    updateBannerView.visibility = View.GONE
                }
            }
        }

        lifecycleScope.launch {
            controllerManager.snapshot.collectLatest { snap ->
                val active = snap.active
                if (active != null) {
                    val bat = active.batteryPercent?.let { " • $it%" } ?: ""
                    val label = "${active.name} (${tr(active.transport)}$bat)"
                    controllerStatusView.text = "${tr("Controller")}: $label"
                    controllerStatusView.setTextColor(UiHelper.CREAM)
                    controlsSubView.text = label
                } else {
                    controllerStatusView.text = tr("Controller: None attached (Touch overlay available)")
                    controllerStatusView.setTextColor(UiHelper.MUTED)
                    controlsSubView.text = tr("Touchpad")
                }
            }
        }
    }

    private fun launchStream() {
        val state = service.uiState.value
        if (state.activeRegistration == null) {
            ConsoleSetupDialog.show(this, service, lifecycleScope)
            return
        }

        startPlayBtn.isEnabled = false
        startPlayBtn.text = tr("Connecting…")

        lifecycleScope.launch {
            try {
                val (reg, pendingGame) = withContext(Dispatchers.IO) {
                    service.prepareStreamBeforeLaunch()
                }
                val s = service.uiState.value.settings
                val codec = s.codec.chiakiCodec
                val baseProfile = ConnectVideoProfile.preset(s.resolutionPreset(), s.fpsPreset(), codec)
                val profile = baseProfile.copy(bitrate = s.bitrateKbps)
                val registBytes = android.util.Base64.decode(reg.registKeyBase64, android.util.Base64.DEFAULT)
                val morningBytes = hexToBytes(reg.morningHex)

                val isOrbitLink = reg.host == "127.0.0.1"
                val info = ConnectInfo(
                    ps5 = reg.isPs5,
                    host = reg.host,
                    registKey = registBytes,
                    morning = morningBytes,
                    videoProfile = profile,
                    enableKeyboard = s.keyboardEnabled,
                    enableDualsense = true,
                    disableAudio = s.disableAudio,
                    disableVideo = s.disableVideo,
                    packetLossMax = s.packetLossMax,
                    enableIdrOnFecFailure = s.enableIdrOnFecFailure,
                    hardwareDecoding = s.hardwareDecoding,
                    mtuMax = if (isOrbitLink) 1180 else 0,
                    avReorderTimeoutUs = if (isOrbitLink) 36000 else 0
                )

                val intent = Intent(this@MainActivity, StreamActivity::class.java).apply {
                    putExtra(StreamActivity.EXTRA_CONNECT_INFO, info)
                    putExtra(StreamActivity.EXTRA_PENDING_GAME, pendingGame)
                }
                startActivity(intent)
            } catch (e: FlowException) {
                UiHelper.toast(this@MainActivity, e.message.ifBlank { tr("Unable to start stream") })
                if (e.code in SETUP_REQUIRED_CODES) {
                    ConsoleSetupDialog.show(this@MainActivity, service, lifecycleScope)
                }
            } catch (e: Exception) {
                UiHelper.toast(this@MainActivity, e.message ?: tr("Connection failed"))
            } finally {
                startPlayBtn.isEnabled = true
                startPlayBtn.text = tr("Start playing")
            }
        }
    }

    private companion object {
        val SETUP_REQUIRED_CODES = setOf(
            "state",
            "locked",
            "activation_required",
            "remote_play_disabled",
            "recovery_required",
            "setup_unavailable",
            "version_mismatch",
            "user_changed",
            "link_removed"
        )
    }

    private fun hexToBytes(hex: String): ByteArray {
        val clean = hex.trim()
        if (clean.length % 2 != 0) return ByteArray(0)
        return ByteArray(clean.length / 2) { i ->
            clean.substring(i * 2, i * 2 + 2).toInt(16).toByte()
        }
    }
}
