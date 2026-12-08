package dev.orbitplay.android.ui

import android.content.Intent
import android.os.Bundle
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
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.input.BluetoothControllerManager
import dev.orbitplay.android.input.DualSenseUsbManager
import dev.orbitplay.android.lib.Codec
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

    private lateinit var consoleStatusView: TextView
    private lateinit var controllerStatusView: TextView
    private lateinit var updateBannerView: TextView
    private lateinit var messageBannerView: TextView

    private lateinit var startPlayBtn: Button
    private lateinit var playbackBtn: Button
    private lateinit var controlsBtn: Button
    private lateinit var consoleSetupBtn: Button
    private lateinit var settingsBtn: Button
    private lateinit var helperExportBtn: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Ensure service & OrbitI18n are initialized before building any UI labels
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
            val p = UiHelper.dp(this@MainActivity, 18)
            setPadding(p, p, p, p)
        }

        // Brand Header with Bit Press artwork
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
        }
        val mark = ImageView(this).apply {
            setImageResource(R.drawable.orbit_mark)
            val sz = UiHelper.dp(this@MainActivity, 44)
            layoutParams = LinearLayout.LayoutParams(sz, sz).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 12)
            }
        }
        val wordmark = ImageView(this).apply {
            setImageResource(R.drawable.orbit_play_wordmark)
            adjustViewBounds = true
            layoutParams = LinearLayout.LayoutParams(
                UiHelper.dp(this@MainActivity, 210),
                UiHelper.dp(this@MainActivity, 44)
            )
            scaleType = ImageView.ScaleType.FIT_START
        }
        header.addView(mark)
        header.addView(wordmark)
        content.addView(header)

        content.addView(UiHelper.space(this, 8))
        content.addView(
            UiHelper.bodyText(
                this,
                tr("PS5 & PS4 Remote Play • Orbit Link • DualSense"),
                muted = true,
                sizeSp = 13f
            )
        )

        content.addView(UiHelper.space(this, 10))

        // Update notice banner
        updateBannerView = UiHelper.bodyText(this, "", muted = false, sizeSp = 13f).apply {
            setTextColor(UiHelper.YELLOW)
            visibility = View.GONE
            setPadding(0, 0, 0, UiHelper.dp(this@MainActivity, 8))
        }
        content.addView(updateBannerView)

        // Status Card
        val statusCard = UiHelper.panelContainer(this)
        consoleStatusView = UiHelper.titleText(this, "", 16f)
        controllerStatusView = UiHelper.bodyText(this, "", muted = true, sizeSp = 13f)
        messageBannerView = UiHelper.bodyText(this, "", muted = false, sizeSp = 13f).apply {
            setTextColor(UiHelper.MUTED)
            setPadding(0, UiHelper.dp(this@MainActivity, 6), 0, 0)
        }
        statusCard.addView(consoleStatusView)
        statusCard.addView(UiHelper.space(this, 4))
        statusCard.addView(controllerStatusView)
        statusCard.addView(messageBannerView)
        content.addView(statusCard)

        content.addView(UiHelper.space(this, 16))

        // Main Action Panel
        val menuPanel = UiHelper.panelContainer(this)
        startPlayBtn = UiHelper.primaryButton(this, tr("Start playing")) {
            launchStream()
        }
        menuPanel.addView(startPlayBtn)
        menuPanel.addView(UiHelper.space(this, 10))

        val row1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        playbackBtn = UiHelper.secondaryButton(this, tr("Playback")) {
            PlaybackDialog.show(this, service)
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        controlsBtn = UiHelper.secondaryButton(this, tr("Controls")) {
            ControlsDialog.show(this, service, controllerManager, lifecycleScope)
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        row1.addView(playbackBtn)
        row1.addView(UiHelper.space(this, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(this@MainActivity, 8), 1)
        })
        row1.addView(controlsBtn)
        menuPanel.addView(row1)
        menuPanel.addView(UiHelper.space(this, 8))

        val row2 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        consoleSetupBtn = UiHelper.secondaryButton(this, tr("Console setup")) {
            ConsoleSetupDialog.show(this, service, lifecycleScope)
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        settingsBtn = UiHelper.secondaryButton(this, tr("Settings")) {
            SettingsDialog.show(this, service) { recreate() }
        }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        row2.addView(consoleSetupBtn)
        row2.addView(UiHelper.space(this, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(this@MainActivity, 8), 1)
        })
        row2.addView(settingsBtn)
        menuPanel.addView(row2)
        menuPanel.addView(UiHelper.space(this, 8))

        helperExportBtn = UiHelper.secondaryButton(this, tr("Get PS5 helper (orbit-play.elf)")) {
            val file = service.exportHelperElfFile(cacheDir)
            ConsoleSetupDialog.shareGeneratedFile(this, file, "application/octet-stream")
        }
        menuPanel.addView(helperExportBtn)
        content.addView(menuPanel)

        content.addView(UiHelper.space(this, 12))
        content.addView(
            UiHelper.bodyText(
                this,
                tr("Orbit Play Android v{version} • chiaki-ng Engine", "version" to service.uiState.value.version),
                muted = true,
                sizeSp = 12f
            )
        )

        scroll.addView(content)
        root.addView(scroll)
        setContentView(root)
    }

    private fun observeState() {
        lifecycleScope.launch {
            service.uiState.collectLatest { st ->
                val reg = st.activeRegistration
                val routeTag = when {
                    st.linkInfo.online -> " • ${tr("Orbit Link")}" +
                        (st.linkInfo.rttMs?.let { " (${it}ms)" } ?: "")
                    st.host.isNotBlank() -> " • ${tr("Home LAN")}"
                    else -> ""
                }
                consoleStatusView.text = if (reg != null) {
                    val user = st.user ?: reg.nickname
                    "${tr("Ready")}: $user @ ${st.host.ifBlank { reg.host }}$routeTag"
                } else if (st.host.isNotBlank()) {
                    "${tr("Console")}: ${st.host} (${UiHelper.stageLabel(st.stage)})"
                } else {
                    tr("No console configured yet")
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
                controllerStatusView.text = if (active != null) {
                    val bat = active.batteryPercent?.let { " • $it%" } ?: ""
                    "${tr("Controller")}: ${active.name} (${tr(active.transport)}$bat)"
                } else {
                    tr("Controller: None attached (Touch overlay available)")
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
