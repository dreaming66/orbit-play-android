package dev.orbitplay.android.ui

import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import dev.orbitplay.android.OrbitPlayApp
import dev.orbitplay.android.R
import dev.orbitplay.android.data.StreamCodec
import dev.orbitplay.android.data.ThemeMode
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.input.BluetoothControllerManager
import dev.orbitplay.android.input.DualSenseUsbManager
import dev.orbitplay.android.lib.ConnectInfo
import dev.orbitplay.android.lib.ConnectVideoProfile
import dev.orbitplay.android.protocol.FlowException
import dev.orbitplay.android.service.OrbitStage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainActivity : AppCompatActivity() {

    private val service by lazy { (application as OrbitPlayApp).service }
    private lateinit var usbDualSense: DualSenseUsbManager
    private lateinit var controllerManager: BluetoothControllerManager

    private lateinit var routePillView: TextView
    private lateinit var consoleStatusView: TextView
    private lateinit var consoleSubView: TextView
    private lateinit var stagePillView: TextView
    private lateinit var controllerChipView: TextView
    private lateinit var profileChipView: TextView
    private lateinit var hudChipView: TextView
    private lateinit var updateBannerView: TextView
    private lateinit var messageBannerView: TextView
    private lateinit var wakeBtn: ImageView
    private lateinit var startPlayBtn: Button

    private lateinit var pageContainer: FrameLayout
    private lateinit var playScroll: ScrollView
    private lateinit var videoScroll: ScrollView
    private lateinit var controlsScroll: ScrollView
    private lateinit var hostScroll: ScrollView

    private val navTabs = mutableListOf<Triple<LinearLayout, ImageView, TextView>>()
    private var currentTab = TAB_PLAY
    private var controlsJob: Job? = null
    private var hostJob: Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        // Ensure service & ThemeMode are resolved before inflating Activity decor
        val initialSettings = service.uiState.value.settings
        UiHelper.applyThemeMode(initialSettings.themeMode)
        super.onCreate(savedInstanceState)

        UiHelper.syncPalette(this)
        val dark = UiHelper.isDarkMode(this)
        val insetsCtrl = WindowCompat.getInsetsController(window, window.decorView)
        insetsCtrl.isAppearanceLightStatusBars = !dark
        insetsCtrl.isAppearanceLightNavigationBars = !dark

        currentTab = savedInstanceState?.getInt(KEY_ACTIVE_TAB, TAB_PLAY)
            ?: pendingRestoreTab.also { pendingRestoreTab = TAB_PLAY }

        usbDualSense = DualSenseUsbManager(this)
        controllerManager = BluetoothControllerManager(this, usbDualSense)

        buildUi()
        observeState()
        selectTab(currentTab, animate = false)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(KEY_ACTIVE_TAB, currentTab)
    }

    override fun onResume() {
        super.onResume()
        controllerManager.updateSettings(service.uiState.value.settings)
        controllerManager.start(enableMotionSensors = false)
        service.discoveryManager.active = (currentTab == TAB_HOST)
    }

    override fun onPause() {
        super.onPause()
        controllerManager.stop()
        service.discoveryManager.active = false
    }

    override fun onDestroy() {
        controlsJob?.cancel()
        hostJob?.cancel()
        super.onDestroy()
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

        // ---- Top App Header ----
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val h = UiHelper.dp(this@MainActivity, 18)
            val v = UiHelper.dp(this@MainActivity, 12)
            setPadding(h, v, h, UiHelper.dp(this@MainActivity, 6))
        }
        val mark = ImageView(this).apply {
            setImageResource(R.drawable.orbit_mark)
            val sz = UiHelper.dp(this@MainActivity, 38)
            layoutParams = LinearLayout.LayoutParams(sz, sz).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 12)
            }
        }
        val titleCol = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        titleCol.addView(UiHelper.titleText(this, "Orbit Play", 21f))
        routePillView = UiHelper.pillBadge(this, tr("Home LAN")).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 8)
            }
        }
        val themeToggleBtn = ImageView(this).apply {
            setImageResource(R.drawable.ic_theme)
            imageTintList = ColorStateList.valueOf(UiHelper.CREAM)
            background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bitpress_btn_secondary)
            val p = UiHelper.dp(this@MainActivity, 8)
            setPadding(p, p, p, p)
            val sz = UiHelper.dp(this@MainActivity, 38)
            layoutParams = LinearLayout.LayoutParams(sz, sz)
            UiHelper.attachPressFeedback(this, 0.92f)
            setOnClickListener { cycleThemeModeQuick() }
        }
        header.addView(mark)
        header.addView(titleCol)
        header.addView(routePillView)
        header.addView(themeToggleBtn)
        root.addView(header)

        // ---- Main Content Pages ----
        pageContainer = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        }

        playScroll = wrapScroll(buildPlayTab())
        videoScroll = wrapScroll(LinearLayout(this).apply { orientation = LinearLayout.VERTICAL })
        controlsScroll = wrapScroll(LinearLayout(this).apply { orientation = LinearLayout.VERTICAL })
        hostScroll = wrapScroll(LinearLayout(this).apply { orientation = LinearLayout.VERTICAL })

        pageContainer.addView(playScroll)
        pageContainer.addView(videoScroll)
        pageContainer.addView(controlsScroll)
        pageContainer.addView(hostScroll)
        root.addView(pageContainer)

        // ---- Floating Bottom Navigation Bar ----
        val navShell = FrameLayout(this).apply {
            val h = UiHelper.dp(this@MainActivity, 14)
            val b = UiHelper.dp(this@MainActivity, 10)
            setPadding(h, UiHelper.dp(this@MainActivity, 4), h, b)
        }
        val navBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = ContextCompat.getDrawable(this@MainActivity, R.drawable.orbit_nav_bar)
            val pv = UiHelper.dp(this@MainActivity, 6)
            val ph = UiHelper.dp(this@MainActivity, 8)
            setPadding(ph, pv, ph, pv)
        }

        val tabSpecs = listOf(
            Triple(TAB_PLAY, R.drawable.ic_nav_play, tr("Play")),
            Triple(TAB_VIDEO, R.drawable.ic_nav_video, tr("Video")),
            Triple(TAB_CONTROLS, R.drawable.ic_nav_gamepad, tr("Controls")),
            Triple(TAB_HOST, R.drawable.ic_nav_host, tr("Host & System"))
        )
        navTabs.clear()
        for ((index, iconRes, label) in tabSpecs) {
            val item = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                val py = UiHelper.dp(this@MainActivity, 7)
                val px = UiHelper.dp(this@MainActivity, 4)
                setPadding(px, py, px, py)
                isClickable = true
                isFocusable = true
                UiHelper.attachPressFeedback(this, 0.94f)
                setOnClickListener { selectTab(index, animate = true) }
            }
            val icon = ImageView(this).apply {
                setImageResource(iconRes)
                val sz = UiHelper.dp(this@MainActivity, 22)
                layoutParams = LinearLayout.LayoutParams(sz, sz)
            }
            val tv = TextView(this).apply {
                text = label
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                maxLines = 1
                setPadding(0, UiHelper.dp(this@MainActivity, 3), 0, 0)
            }
            item.addView(icon)
            item.addView(tv)
            navTabs += Triple(item, icon, tv)
            navBar.addView(item, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        navShell.addView(navBar)
        root.addView(navShell)

        ViewCompat.setOnApplyWindowInsetsListener(root) { _, insets ->
            val sys = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            header.setPadding(
                UiHelper.dp(this, 18) + sys.left,
                UiHelper.dp(this, 10) + sys.top,
                UiHelper.dp(this, 18) + sys.right,
                UiHelper.dp(this, 6)
            )
            navShell.setPadding(
                UiHelper.dp(this, 14) + sys.left,
                UiHelper.dp(this, 4),
                UiHelper.dp(this, 14) + sys.right,
                UiHelper.dp(this, 10) + sys.bottom
            )
            insets
        }

        setContentView(root)
    }

    private fun wrapScroll(inner: View): ScrollView = ScrollView(this).apply {
        isFillViewport = true
        val h = UiHelper.dp(this@MainActivity, 18)
        val b = UiHelper.dp(this@MainActivity, 16)
        setPadding(h, UiHelper.dp(this@MainActivity, 8), h, b)
        clipToPadding = false
        addView(inner)
    }

    private fun buildPlayTab(): LinearLayout {
        val content = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        updateBannerView = UiHelper.pillBadge(
            this,
            "",
            fgColor = UiHelper.AMBER,
            bgColor = UiHelper.CARD,
            strokeColor = UiHelper.AMBER
        ).apply {
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = UiHelper.dp(this@MainActivity, 10) }
        }
        content.addView(updateBannerView)

        // ---- Hero Command Card ----
        val heroCard = UiHelper.heroCardContainer(this)
        val heroTop = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        consoleStatusView = UiHelper.displayText(this, "", 27f).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginEnd = UiHelper.dp(this@MainActivity, 10)
            }
        }
        stagePillView = UiHelper.pillBadge(this, "")
        heroTop.addView(consoleStatusView)
        heroTop.addView(stagePillView)
        heroCard.addView(heroTop)

        consoleSubView = UiHelper.monoText(this, "", muted = true, sizeSp = 13f).apply {
            setPadding(0, UiHelper.dp(this@MainActivity, 4), 0, 0)
        }
        heroCard.addView(consoleSubView)

        messageBannerView = UiHelper.bodyText(this, "", muted = true, sizeSp = 14f).apply {
            setPadding(0, UiHelper.dp(this@MainActivity, 10), 0, UiHelper.dp(this@MainActivity, 14))
        }
        heroCard.addView(messageBannerView)

        // Status chips row (tappable directly to respective studio tabs)
        val chipsCol = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val chipRow1 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        profileChipView = UiHelper.pillBadge(this, "").apply {
            UiHelper.attachPressFeedback(this, 0.96f)
            setOnClickListener { selectTab(TAB_VIDEO, animate = true) }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = UiHelper.dp(this@MainActivity, 8) }
        }
        hudChipView = UiHelper.pillBadge(this, "").apply {
            UiHelper.attachPressFeedback(this, 0.96f)
            setOnClickListener { selectTab(TAB_VIDEO, animate = true) }
        }
        chipRow1.addView(profileChipView)
        chipRow1.addView(hudChipView)
        chipsCol.addView(chipRow1)

        controllerChipView = UiHelper.pillBadge(this, "").apply {
            UiHelper.attachPressFeedback(this, 0.96f)
            setOnClickListener { selectTab(TAB_CONTROLS, animate = true) }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = UiHelper.dp(this@MainActivity, 8) }
        }
        chipsCol.addView(controllerChipView)
        heroCard.addView(chipsCol)

        content.addView(heroCard)
        content.addView(UiHelper.space(this, 18))

        // ---- Primary CTA + Wake Button Row ----
        val ctaRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        startPlayBtn = UiHelper.primaryButton(this, tr("Start playing")) {
            launchStream()
        }.apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
            minHeight = UiHelper.dp(this@MainActivity, 60)
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        wakeBtn = ImageView(this).apply {
            setImageResource(R.drawable.ic_wake)
            imageTintList = ColorStateList.valueOf(UiHelper.CREAM)
            background = ContextCompat.getDrawable(this@MainActivity, R.drawable.bitpress_btn_secondary)
            val p = UiHelper.dp(this@MainActivity, 16)
            setPadding(p, p, p, p)
            val sz = UiHelper.dp(this@MainActivity, 60)
            layoutParams = LinearLayout.LayoutParams(sz, sz).apply {
                marginStart = UiHelper.dp(this@MainActivity, 10)
            }
            contentDescription = tr("Wake up")
            UiHelper.attachPressFeedback(this, 0.94f)
            setOnClickListener {
                service.sendWakeupToSelected()
                UiHelper.toast(this@MainActivity, tr("Wakeup packet sent"))
            }
        }
        ctaRow.addView(startPlayBtn)
        ctaRow.addView(wakeBtn)
        content.addView(ctaRow)

        content.addView(UiHelper.space(this, 18))
        content.addView(
            UiHelper.bodyText(
                this,
                tr("Orbit Play Android v{version} • chiaki-ng Engine", "version" to service.uiState.value.version),
                muted = true,
                sizeSp = 12f
            ).apply { gravity = Gravity.CENTER_HORIZONTAL }
        )
        return content
    }

    private fun selectTab(index: Int, animate: Boolean) {
        currentTab = index
        service.discoveryManager.active = (index == TAB_HOST)

        // Rebuild dynamic tab views when entering them so state (e.g. HUD toggle / controller) stays fresh
        when (index) {
            TAB_VIDEO -> {
                videoScroll.removeAllViews()
                videoScroll.addView(PlaybackDialog.buildView(this, service))
            }
            TAB_CONTROLS -> {
                controlsJob?.cancel()
                controlsScroll.removeAllViews()
                val (view, job) = ControlsDialog.buildView(this, service, controllerManager, lifecycleScope)
                controlsJob = job
                controlsScroll.addView(view)
            }
            TAB_HOST -> {
                hostJob?.cancel()
                hostScroll.removeAllViews()
                val hostRoot = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
                hostRoot.addView(
                    SettingsDialog.buildView(
                        this,
                        service,
                        onThemeChanged = { persistTabAndRecreate(TAB_HOST) },
                        onLanguageChanged = { persistTabAndRecreate(TAB_HOST) }
                    )
                )
                val (setupView, job) = ConsoleSetupDialog.buildView(this, service, lifecycleScope, activateDiscovery = true)
                hostJob = job
                hostRoot.addView(UiHelper.space(this, 6))
                hostRoot.addView(setupView)
                hostScroll.addView(hostRoot)
            }
        }

        val pages = listOf(playScroll, videoScroll, controlsScroll, hostScroll)
        pages.forEachIndexed { idx, v ->
            val show = idx == index
            if (show) {
                v.visibility = View.VISIBLE
                if (animate) {
                    v.alpha = 0f
                    v.translationY = UiHelper.dp(this, 10).toFloat()
                    v.animate().alpha(1f).translationY(0f).setDuration(170).start()
                } else {
                    v.alpha = 1f
                    v.translationY = 0f
                }
            } else {
                v.visibility = View.GONE
            }
        }

        navTabs.forEachIndexed { idx, (tab, icon, label) ->
            val active = idx == index
            if (active) {
                tab.background = GradientDrawable().apply {
                    cornerRadius = UiHelper.dp(this@MainActivity, 16).toFloat()
                    setColor(Color.argb(if (UiHelper.isDarkMode(this@MainActivity)) 50 else 28, 37, 99, 235))
                }
                icon.imageTintList = ColorStateList.valueOf(UiHelper.ACCENT)
                label.setTextColor(UiHelper.ACCENT)
                label.typeface = UiHelper.boldFont()
            } else {
                tab.background = null
                icon.imageTintList = ColorStateList.valueOf(UiHelper.MUTED)
                label.setTextColor(UiHelper.MUTED)
                label.typeface = UiHelper.mediumFont()
            }
        }
    }

    private fun cycleThemeModeQuick() {
        val next = when (service.uiState.value.settings.themeMode) {
            ThemeMode.SYSTEM -> if (UiHelper.isDarkMode(this)) ThemeMode.LIGHT else ThemeMode.DARK
            ThemeMode.LIGHT -> ThemeMode.DARK
            ThemeMode.DARK -> ThemeMode.LIGHT
        }
        val latest = service.uiState.value.settings
        service.updateSettings(latest.copy(themeMode = next))
        UiHelper.applyThemeMode(next)
        UiHelper.toast(this, if (next == ThemeMode.LIGHT) tr("Light") else tr("Dark"))
        persistTabAndRecreate(currentTab)
    }

    private fun persistTabAndRecreate(tabIndex: Int) {
        pendingRestoreTab = tabIndex
        recreate()
    }

    private fun observeState() {
        lifecycleScope.launch {
            service.uiState.collectLatest { st ->
                val reg = st.activeRegistration
                val targetHost = st.host.ifBlank { reg?.host.orEmpty() }
                val dark = UiHelper.isDarkMode(this@MainActivity)

                if (st.linkInfo.online) {
                    val rtt = st.linkInfo.rttMs?.let { " ${it}ms" } ?: ""
                    UiHelper.updatePillBadge(
                        routePillView,
                        "${tr("Orbit Link")}$rtt",
                        UiHelper.OK,
                        if (dark) Color.parseColor("#0F2D24") else Color.parseColor("#D1FAE5"),
                        UiHelper.OK
                    )
                } else if (targetHost.isNotBlank()) {
                    UiHelper.updatePillBadge(
                        routePillView,
                        tr("Home LAN"),
                        UiHelper.YELLOW,
                        if (dark) Color.parseColor("#11263C") else Color.parseColor("#E0F2FE"),
                        UiHelper.YELLOW
                    )
                } else {
                    UiHelper.updatePillBadge(
                        routePillView,
                        tr("No host"),
                        UiHelper.MUTED,
                        UiHelper.CARD,
                        UiHelper.LINE
                    )
                }

                if (reg != null) {
                    val user = st.user ?: reg.nickname
                    val model = if (reg.isPs5) "PS5" else "PS4"
                    consoleStatusView.text = "$model · $user"
                    consoleSubView.text = targetHost
                    consoleSubView.visibility = View.VISIBLE
                    wakeBtn.visibility = View.VISIBLE
                    startPlayBtn.text = tr("Start playing")
                    UiHelper.updatePillBadge(
                        stagePillView,
                        tr("Ready"),
                        UiHelper.OK,
                        if (dark) Color.parseColor("#0F2D24") else Color.parseColor("#D1FAE5"),
                        UiHelper.OK
                    )
                } else if (st.host.isNotBlank()) {
                    consoleStatusView.text = st.host
                    consoleSubView.text = UiHelper.stageLabel(st.stage)
                    consoleSubView.visibility = View.VISIBLE
                    wakeBtn.visibility = View.GONE
                    startPlayBtn.text = tr("Console setup")
                    UiHelper.updatePillBadge(
                        stagePillView,
                        UiHelper.stageLabel(st.stage),
                        UiHelper.AMBER,
                        if (dark) Color.parseColor("#2B2112") else Color.parseColor("#FEF3C7"),
                        UiHelper.AMBER
                    )
                } else {
                    consoleStatusView.text = tr("No console configured yet")
                    consoleSubView.visibility = View.GONE
                    wakeBtn.visibility = View.GONE
                    startPlayBtn.text = tr("Console setup")
                    UiHelper.updatePillBadge(
                        stagePillView,
                        UiHelper.stageLabel(st.stage),
                        UiHelper.MUTED,
                        UiHelper.CARD,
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
                        if (reg != null || st.stage == OrbitStage.READY) tr("Press Start playing to connect.")
                        else tr("Open Console setup to find, pair, or wake your PS5 / PS4.")
                    }
                }

                val s = st.settings
                val codecName = when (s.codec) {
                    StreamCodec.H264 -> "H.264"
                    StreamCodec.HEVC -> "HEVC"
                    StreamCodec.HEVC_HDR -> "HEVC HDR"
                }
                UiHelper.updatePillBadge(
                    profileChipView,
                    "${s.resolution}p · ${s.fps}fps · $codecName · ${s.bitrateKbps / 1000} Mbps",
                    UiHelper.YELLOW,
                    UiHelper.CARD,
                    UiHelper.LINE
                )

                if (s.showHud) {
                    UiHelper.updatePillBadge(
                        hudChipView,
                        tr("HUD ON"),
                        UiHelper.OK,
                        if (dark) Color.parseColor("#0F2D24") else Color.parseColor("#D1FAE5"),
                        UiHelper.OK
                    )
                } else {
                    UiHelper.updatePillBadge(
                        hudChipView,
                        tr("HUD OFF"),
                        UiHelper.MUTED,
                        UiHelper.CARD,
                        UiHelper.LINE
                    )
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
                if (active != null) {
                    val bat = active.batteryPercent?.let { " · $it%" } ?: ""
                    UiHelper.updatePillBadge(
                        controllerChipView,
                        "${active.name} (${tr(active.transport)}$bat)",
                        UiHelper.CREAM,
                        UiHelper.CARD,
                        UiHelper.LINE
                    )
                } else {
                    UiHelper.updatePillBadge(
                        controllerChipView,
                        tr("Controller: None attached (Touch overlay available)"),
                        UiHelper.MUTED,
                        UiHelper.CARD,
                        UiHelper.LINE
                    )
                }
            }
        }
    }

    private fun launchStream() {
        val state = service.uiState.value
        if (state.activeRegistration == null) {
            selectTab(TAB_HOST, animate = true)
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
                    selectTab(TAB_HOST, animate = true)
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
        const val TAB_PLAY = 0
        const val TAB_VIDEO = 1
        const val TAB_CONTROLS = 2
        const val TAB_HOST = 3
        const val KEY_ACTIVE_TAB = "active_tab"
        var pendingRestoreTab: Int = TAB_PLAY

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
