package dev.orbitplay.android.ui

import android.Manifest
import android.app.AlertDialog
import android.app.PictureInPictureParams
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.util.Rational
import android.view.*
import android.widget.*
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import dev.orbitplay.android.OrbitPlayApp
import dev.orbitplay.android.R
import dev.orbitplay.android.data.PictureMode
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.input.*
import dev.orbitplay.android.lib.*
import java.io.File
import java.util.concurrent.Executors
import kotlin.math.roundToInt

class StreamActivity : AppCompatActivity(), SurfaceHolder.Callback {

    companion object {
        const val EXTRA_CONNECT_INFO = "connect_info"
        const val EXTRA_PENDING_GAME = "pending_game"
        private const val MAX_RECONNECT_ATTEMPTS = 3
    }

    private val service by lazy { (application as OrbitPlayApp).service }
    private lateinit var connectInfo: ConnectInfo
    private var pendingGameId: String? = null

    private lateinit var rootLayout: FrameLayout
    private lateinit var surfaceView: SurfaceView
    private val controllerLock = Any()
    private val mergedControllerState = ControllerState()
    private lateinit var touchControlsView: TouchControlsView
    private lateinit var topLeftHudText: TextView
    private lateinit var hudOverlay: LinearLayout
    private lateinit var menuHandleBtn: TextView
    private lateinit var statsText: TextView
    private lateinit var micBtn: Button
    private lateinit var soundBtn: Button
    private lateinit var touchBtn: Button
    private lateinit var statusBanner: TextView

    private lateinit var usbDualSense: DualSenseUsbManager
    private lateinit var controllerManager: BluetoothControllerManager
    private lateinit var micStreamer: MicStreamer

    private var session: Session? = null
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var userRequestedStop = false
    private val leaseReleased = java.util.concurrent.atomic.AtomicBoolean(false)
    private var reconnectAttempts = 0
    private var soundMuted = false
    private var micActive = false
    private var touchMode = TouchControlMode.HIDDEN
    private var topMenuExpanded = true
    private var pendingGameLaunched = false
    private var keyboardDialog: AlertDialog? = null
    private var keyboardInput: EditText? = null
    private var ignoreKeyboardWatcher = false
    private var activeMenuDialog: AlertDialog? = null

    private val requestMicPerm = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            startMicrophone()
        } else {
            UiHelper.toast(this, tr("Microphone permission is required for PS5 voice chat"))
        }
    }

    private val statsAndLeaseLoop = object : Runnable {
        override fun run() {
            val s = session ?: return
            if (userRequestedStop) return
            ioExecutor.execute {
                if (userRequestedStop) return@execute
                try {
                    service.renewSessionLeaseIfNeeded()
                } catch (_: Exception) {
                }
            }
            val vs = s.getVideoStats()
            val link = service.uiState.value.linkInfo
            val route = if (link.online) {
                val rtt = link.rttMs?.let { " ${it}ms" } ?: ""
                "${tr("Orbit Link")}$rtt"
            } else {
                tr("LAN")
            }
            val netRttMs = if (link.online && link.rttMs != null) {
                link.rttMs
            } else {
                vs.rttMs.roundToInt().coerceAtLeast(1)
            }
            val totalLatencyMs = (netRttMs + vs.decodeMs.roundToInt()).coerceAtLeast(1)
            val lossPct = vs.packetLoss * 100.0
            val dec = if (vs.isHardwareDecoder) tr("HW") else tr("SW")

            statsText.text = "%.1f fps • %.1f%% %s • %s • %s".format(
                vs.fps,
                lossPct,
                tr("loss"),
                dec,
                route
            )

            topLeftHudText.text = "%.1f FPS · %dms · %.1f%%".format(
                vs.fps,
                totalLatencyMs,
                lossPct
            )
            topLeftHudText.setTextColor(
                when {
                    lossPct >= 5.0 -> Color.argb(230, 251, 113, 133)
                    lossPct >= 1.0 -> Color.argb(230, 251, 191, 36)
                    else -> Color.argb(205, 255, 255, 255)
                }
            )
            applyHudVisibility()
            mainHandler.postDelayed(this, 600L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val info = if (Build.VERSION.SDK_INT >= 33) {
            intent.getParcelableExtra(EXTRA_CONNECT_INFO, ConnectInfo::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent.getParcelableExtra(EXTRA_CONNECT_INFO)
        }
        if (info == null) {
            finish()
            return
        }
        connectInfo = info
        pendingGameId = intent.getStringExtra(EXTRA_PENDING_GAME)

        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()

        usbDualSense = DualSenseUsbManager(this)
        controllerManager = BluetoothControllerManager(this, usbDualSense)
        micStreamer = MicStreamer(this)

        val settings = service.uiState.value.settings
        soundMuted = !settings.soundEnabled
        touchMode = when {
            settings.touchpadOnly -> TouchControlMode.TOUCHPAD_ONLY
            settings.onScreenControls -> TouchControlMode.GAMEPAD
            else -> TouchControlMode.HIDDEN
        }
        controllerManager.updateSettings(settings)

        buildUi()
        startSession()
    }

    private fun hideSystemBars() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val ctrl = WindowCompat.getInsetsController(window, window.decorView)
        ctrl.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        ctrl.hide(WindowInsetsCompat.Type.systemBars())
    }

    private fun buildUi() {
        rootLayout = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
        }

        surfaceView = SurfaceView(this).apply {
            holder.addCallback(this@StreamActivity)
            isFocusable = true
            isFocusableInTouchMode = true
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                setOnCapturedPointerListener { _, ev ->
                    controllerManager.handleTouchpadOrMouseEvent(ev, captured = true)
                }
            }
            setOnClickListener { toggleTopMenu() }
        }
        rootLayout.addView(
            surfaceView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT,
                Gravity.CENTER
            )
        )
        rootLayout.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            applyPictureModeLayout()
        }

        touchControlsView = TouchControlsView(this).apply {
            mode = touchMode
            onStateChanged = { pushMergedControllerState() }
            isTopMenuOpen = { topMenuExpanded }
            onBlankAreaTap = {
                if (mode == TouchControlMode.GAMEPAD || topMenuExpanded) {
                    toggleTopMenu()
                }
            }
        }
        rootLayout.addView(
            touchControlsView,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        )

        // Top-Left Corner Text-Only Translucent HUD (no window/box)
        topLeftHudText = UiHelper.monoText(this, "0.0 FPS · --ms · 0.0%", muted = false, sizeSp = 9.5f).apply {
            setTextColor(Color.argb(205, 255, 255, 255))
            setShadowLayer(4f, 1f, 1f, Color.argb(210, 0, 0, 0))
            background = null
            alpha = 0.80f
            setPadding(0, 0, 0, 0)
            includeFontPadding = false
            isClickable = false
            isFocusable = false
        }
        rootLayout.addView(
            topLeftHudText,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP or Gravity.START
            ).apply {
                topMargin = UiHelper.dp(this@StreamActivity, 3)
                marginStart = UiHelper.dp(this@StreamActivity, 6)
            }
        )

        statusBanner = UiHelper.bodyText(this, tr("Connecting to console…"), muted = false, sizeSp = 13.5f).apply {
            setTextColor(Color.parseColor("#F8FAFC"))
            background = GradientDrawable().apply {
                cornerRadius = UiHelper.dp(this@StreamActivity, 12).toFloat()
                setColor(Color.argb(210, 15, 22, 38))
                setStroke(UiHelper.dp(this@StreamActivity, 1), UiHelper.LINE)
            }
            val ph = UiHelper.dp(this@StreamActivity, 16)
            val pv = UiHelper.dp(this@StreamActivity, 10)
            setPadding(ph, pv, ph, pv)
        }
        rootLayout.addView(
            statusBanner,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER
            )
        )

        // Floating Dark Glass Top Toolbar
        hudOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = GradientDrawable().apply {
                cornerRadius = UiHelper.dp(this@StreamActivity, 14).toFloat()
                setColor(Color.argb(218, 15, 22, 38))
                setStroke(UiHelper.dp(this@StreamActivity, 1), Color.argb(90, 148, 163, 184))
            }
            val ph = UiHelper.dp(this@StreamActivity, 10)
            val pv = UiHelper.dp(this@StreamActivity, 6)
            setPadding(ph, pv, ph, pv)
        }

        statsText = UiHelper.monoText(this, "0.0 fps", muted = false, sizeSp = 11f).apply {
            setTextColor(Color.parseColor("#E2E8F0"))
            setPadding(UiHelper.dp(this@StreamActivity, 4), 0, UiHelper.dp(this@StreamActivity, 8), 0)
        }
        hudOverlay.addView(statsText)

        micBtn = UiHelper.secondaryButton(this, tr("Mic")) { toggleMicrophone() }
        soundBtn = UiHelper.secondaryButton(this, if (soundMuted) tr("Muted") else tr("Sound")) { toggleSound() }
        touchBtn = UiHelper.secondaryButton(this, touchModeLabel(touchMode)) { cycleTouchMode() }

        val psBtn = UiHelper.secondaryButton(this, "PS") {
            ioExecutor.execute { session?.goHome() }
        }
        val pipBtn = UiHelper.secondaryButton(this, tr("PiP")) { enterPipIfSupported() }
        val menuBtn = UiHelper.secondaryButton(this, tr("Menu")) { showQuickMenu() }
        val stopBtn = UiHelper.primaryButton(this, tr("Stop")) { disconnectAndFinish(powerOffPrompt = true) }
        val collapseBtn = UiHelper.secondaryButton(this, "▴") { setTopMenuExpanded(false) }

        listOf(micBtn, soundBtn, touchBtn, psBtn, pipBtn, menuBtn, stopBtn, collapseBtn).forEach { btn ->
            btn.setTextSize(android.util.TypedValue.COMPLEX_UNIT_SP, 12f)
            btn.setPadding(UiHelper.dp(this, 10), UiHelper.dp(this, 6), UiHelper.dp(this, 10), UiHelper.dp(this, 6))
            btn.minHeight = 0
            btn.minWidth = 0
            hudOverlay.addView(btn, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                marginStart = UiHelper.dp(this@StreamActivity, 5)
            })
        }

        rootLayout.addView(
            hudOverlay,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP or Gravity.END
            ).apply {
                topMargin = UiHelper.dp(this@StreamActivity, 10)
                marginEnd = UiHelper.dp(this@StreamActivity, 12)
            }
        )

        // Subtle handle pill when top menu is collapsed
        menuHandleBtn = UiHelper.monoText(this, "☰", muted = false, sizeSp = 13f).apply {
            setTextColor(Color.WHITE)
            background = ContextCompat.getDrawable(this@StreamActivity, R.drawable.orbit_hud_glass)
            alpha = 0.65f
            val ph = UiHelper.dp(this@StreamActivity, 11)
            val pv = UiHelper.dp(this@StreamActivity, 5)
            setPadding(ph, pv, ph, pv)
            visibility = View.GONE
            setOnClickListener { setTopMenuExpanded(true) }
        }
        rootLayout.addView(
            menuHandleBtn,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT,
                FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP or Gravity.END
            ).apply {
                topMargin = UiHelper.dp(this@StreamActivity, 10)
                marginEnd = UiHelper.dp(this@StreamActivity, 12)
            }
        )

        setContentView(rootLayout)
        applyHudVisibility()
        applyPictureModeLayout()
    }

    private fun touchModeLabel(m: TouchControlMode): String = when (m) {
        TouchControlMode.HIDDEN -> tr("Touch Off")
        TouchControlMode.GAMEPAD -> tr("Touch Pad")
        TouchControlMode.TOUCHPAD_ONLY -> tr("Touchpad")
    }

    private fun setTopMenuExpanded(expanded: Boolean) {
        if (isInPictureInPictureMode) return
        topMenuExpanded = expanded
        hudOverlay.visibility = if (expanded) View.VISIBLE else View.GONE
        menuHandleBtn.visibility = if (expanded) View.GONE else View.VISIBLE
    }

    private fun toggleTopMenu() {
        setTopMenuExpanded(!topMenuExpanded)
    }

    private fun applyHudVisibility() {
        val visible = !isInPictureInPictureMode && service.uiState.value.settings.showHud
        topLeftHudText.visibility = if (visible) View.VISIBLE else View.GONE
    }

    private fun applyPictureModeLayout() {
        val cw = rootLayout.width
        val ch = rootLayout.height
        if (cw <= 0 || ch <= 0) return

        val mode = service.uiState.value.settings.pictureMode
        val videoAspect = 16.0 / 9.0
        val containerAspect = cw.toDouble() / ch.toDouble()

        val (tw, th) = when (mode) {
            PictureMode.STRETCH -> cw to ch
            PictureMode.FIT -> {
                if (containerAspect > videoAspect) {
                    (ch * videoAspect).toInt() to ch
                } else {
                    cw to (cw / videoAspect).toInt()
                }
            }
            PictureMode.FILL -> {
                if (containerAspect > videoAspect) {
                    cw to (cw / videoAspect).toInt()
                } else {
                    (ch * videoAspect).toInt() to ch
                }
            }
        }
        val lp = surfaceView.layoutParams as FrameLayout.LayoutParams
        if (lp.width != tw || lp.height != th) {
            lp.width = tw
            lp.height = th
            lp.gravity = Gravity.CENTER
            surfaceView.layoutParams = lp
        }
    }

    private fun startSession() {
        ioExecutor.execute {
            try {
                if (userRequestedStop || isFinishing) return@execute
                val logPath = File(filesDir, "chiaki_session.log").absolutePath
                val s = Session(connectInfo, logPath, false)
                if (userRequestedStop || isFinishing) {
                    s.dispose()
                    return@execute
                }
                s.eventCallback = { ev -> mainHandler.post { handleSessionEvent(ev) } }
                val err = s.start()
                if (!err.isSuccess) {
                    s.dispose()
                    mainHandler.post {
                        handleUnexpectedQuit(QuitReason(-1), err.toString())
                    }
                    return@execute
                }
                if (userRequestedStop || isFinishing) {
                    s.stop()
                    s.dispose()
                    return@execute
                }
                leaseReleased.set(false)
                session = s
                s.setSoundMuted(soundMuted)
                s.setUsbHapticsPcmEnabled(usbDualSense.hasUsbHapticsAudio)
                val sf = surfaceView.holder.surface
                if (sf != null && sf.isValid) {
                    s.setSurface(sf)
                }
                mainHandler.post {
                    mainHandler.removeCallbacks(statsAndLeaseLoop)
                    mainHandler.postDelayed(statsAndLeaseLoop, 600L)
                }
            } catch (e: Exception) {
                mainHandler.post {
                    statusBanner.text = e.message ?: tr("Failed to start stream")
                }
            }
        }
    }

    private fun handleSessionEvent(ev: Event) {
        when (ev) {
            is ConnectedEvent -> {
                reconnectAttempts = 0
                statusBanner.visibility = View.GONE
                val game = pendingGameId
                if (!pendingGameLaunched && !game.isNullOrBlank()) {
                    pendingGameLaunched = true
                    ioExecutor.execute { service.launchPendingGame(game) }
                }
            }

            is LoginPinRequestEvent -> {
                val cached = if (!ev.pinIncorrect) service.getCachedPasscode() else null
                if (!cached.isNullOrBlank()) {
                    session?.setLoginPin(cached)
                } else {
                    if (ev.pinIncorrect) service.clearCachedPasscode()
                    showLoginPinDialog(ev.pinIncorrect)
                }
            }

            is QuitEvent -> {
                if (userRequestedStop) {
                    finish()
                } else {
                    handleUnexpectedQuit(ev.reason, ev.reasonString)
                }
            }

            is RumbleEvent -> {
                controllerManager.handleRumble(ev.left16, ev.right16, ev.source)
            }

            is TriggerEffectsEvent -> {
                usbDualSense.setTriggerEffects(
                    ev.typeLeft,
                    ev.leftBytes,
                    ev.typeRight,
                    ev.rightBytes,
                    service.uiState.value.settings.triggersEnabled
                )
            }

            is HapticIntensityEvent -> usbDualSense.setHapticIntensity(ev.intensityByte)
            is TriggerIntensityEvent -> usbDualSense.setTriggerIntensity(ev.intensityByte)
            is LedColorEvent -> controllerManager.setLedColor(ev.r, ev.g, ev.b)
            is PlayerIndexEvent -> usbDualSense.setPlayerIndex(ev.index)
            is HapticsPcmEvent -> {
                if (service.uiState.value.settings.hapticsEnabled) {
                    usbDualSense.writeHapticsPcm(ev.pcmBytes)
                }
            }
            is MotionResetEvent -> controllerManager.resetMotion()

            is KeyboardOpenedEvent -> showRemoteKeyboardDialog(ev.text)
            is KeyboardTextChangedEvent -> {
                keyboardInput?.let { ed ->
                    if (ed.text.toString() != ev.text) {
                        ignoreKeyboardWatcher = true
                        ed.setText(ev.text)
                        ed.setSelection(ev.text.length)
                        ignoreKeyboardWatcher = false
                    }
                }
            }
            is KeyboardClosedEvent -> {
                keyboardDialog?.dismiss()
                keyboardDialog = null
                keyboardInput = null
            }

            is VideoFecFailureEvent -> Unit
        }
    }

    private fun handleUnexpectedQuit(reason: QuitReason, reasonString: String?) {
        stopNativeSessionOnly()
        val canRetry = service.uiState.value.settings.reconnectEnabled &&
            reason.isError &&
            !reason.toString().contains("refused", ignoreCase = true) &&
            reconnectAttempts < MAX_RECONNECT_ATTEMPTS

        if (canRetry) {
            reconnectAttempts++
            val delayMs = reconnectAttempts * 1200L
            statusBanner.text = "${tr("Reconnecting")} ($reconnectAttempts/$MAX_RECONNECT_ATTEMPTS)…"
            statusBanner.visibility = View.VISIBLE
            mainHandler.postDelayed({
                if (!userRequestedStop && !isFinishing) startSession()
            }, delayMs)
        } else {
            statusBanner.text = reasonString ?: reason.toString()
            statusBanner.visibility = View.VISIBLE
            UiHelper.toast(this, statusBanner.text.toString())
        }
    }

    private fun showLoginPinDialog(incorrect: Boolean) {
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        if (incorrect) {
            box.addView(UiHelper.bodyText(this, tr("Incorrect passcode, try again."), false).apply {
                setTextColor(UiHelper.ERROR)
            })
        }
        val pinInput = UiHelper.inputField(
            this,
            tr("4-digit PS5 / PS4 login passcode"),
            "",
            InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
        )
        val saveCheck = CheckBox(this).apply {
            text = tr("Remember passcode")
            setTextColor(UiHelper.CREAM)
        }
        box.addView(pinInput)
        box.addView(saveCheck)
        box.addView(UiHelper.space(this, 8))

        lateinit var dlg: AlertDialog
        box.addView(
            UiHelper.primaryButton(this, tr("Submit")) {
                val pin = pinInput.text.toString().trim()
                if (saveCheck.isChecked && pin.isNotEmpty()) {
                    service.cachePasscode(pin)
                }
                session?.setLoginPin(pin)
                dlg.dismiss()
            }
        )
        dlg = UiHelper.showDialog(this, tr("Console passcode"), box)
    }

    private fun showRemoteKeyboardDialog(initialText: String) {
        keyboardDialog?.dismiss()
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val ed = UiHelper.inputField(this, tr("Type on console keyboard"), initialText)
        keyboardInput = ed

        ed.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                if (!ignoreKeyboardWatcher) {
                    val txt = s?.toString() ?: ""
                    ioExecutor.execute { session?.keyboardSetText(txt) }
                }
            }
        })
        box.addView(ed)
        box.addView(UiHelper.space(this, 8))

        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(
            UiHelper.primaryButton(this, tr("Done")) {
                ioExecutor.execute { session?.keyboardAccept() }
                keyboardDialog?.dismiss()
            }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        )
        row.addView(UiHelper.space(this, 1).apply {
            layoutParams = LinearLayout.LayoutParams(UiHelper.dp(this@StreamActivity, 8), 1)
        })
        row.addView(
            UiHelper.secondaryButton(this, tr("Cancel")) {
                ioExecutor.execute { session?.keyboardReject() }
                keyboardDialog?.dismiss()
            }.apply { layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
        )
        box.addView(row)

        keyboardDialog = UiHelper.showDialog(this, tr("Console keyboard"), box) {
            ioExecutor.execute { session?.keyboardReject() }
        }
    }

    private fun showQuickMenu() {
        releaseTouchpadCapture()
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val settings = service.uiState.value.settings
        val mode = settings.pictureMode
        val modeLabel = when (mode) {
            PictureMode.FIT -> tr("Fit")
            PictureMode.FILL -> tr("Fill")
            PictureMode.STRETCH -> tr("Stretch")
        }
        val hudStateLabel = if (settings.showHud) tr("HUD ON") else tr("HUD OFF")
        val items = listOf(
            "${tr("Picture size")}: $modeLabel" to {
                val all = PictureMode.entries.toList()
                val next = all[(all.indexOf(mode) + 1) % all.size]
                service.updateSettings(service.uiState.value.settings.copy(pictureMode = next))
                applyPictureModeLayout()
            },
            "${tr("Performance HUD")}: $hudStateLabel" to {
                val cur = service.uiState.value.settings
                service.updateSettings(cur.copy(showHud = !cur.showHud))
                applyHudVisibility()
            },
            tr("PS Home button") to { ioExecutor.execute { session?.goHome() } },
            tr("Reset gyroscope") to { controllerManager.resetMotion() },
            tr("Request video keyframe (IDR)") to { ioExecutor.execute { session?.requestIdr() } },
            tr("Put console into Rest Mode") to {
                ioExecutor.execute { session?.gotoBed() }
            },
            tr("Power off PS5 (Helper)") to {
                ioExecutor.execute { service.requestPs5PowerOff() }
            },
            tr("Picture-in-Picture mini player") to { enterPipIfSupported() },
            tr("Disconnect") to { disconnectAndFinish(powerOffPrompt = true) }
        )

        lateinit var dlg: AlertDialog
        for ((label, action) in items) {
            box.addView(
                UiHelper.secondaryButton(this, label) {
                    dlg.dismiss()
                    action()
                }
            )
            box.addView(UiHelper.space(this, 6))
        }
        dlg = UiHelper.showDialog(this, tr("Stream actions"), box) {
            activeMenuDialog = null
            updateTouchpadCapture()
        }
        dlg.setOnDismissListener {
            activeMenuDialog = null
            updateTouchpadCapture()
        }
        activeMenuDialog = dlg
    }

    private fun updateTouchpadCapture() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val shouldCapture = hasWindowFocus() &&
            !isInPictureInPictureMode &&
            keyboardDialog == null &&
            activeMenuDialog == null
        if (shouldCapture) {
            surfaceView.requestFocus()
            surfaceView.requestPointerCapture()
        } else {
            surfaceView.releasePointerCapture()
        }
    }

    private fun releaseTouchpadCapture() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            surfaceView.releasePointerCapture()
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        updateTouchpadCapture()
    }

    private fun toggleMicrophone() {
        if (micActive) {
            micStreamer.stop(session)
            micActive = false
            usbDualSense.setMicMutedLed(true)
            micBtn.text = tr("Mic")
        } else {
            if (micStreamer.hasRecordPermission()) {
                startMicrophone()
            } else {
                requestMicPerm.launch(Manifest.permission.RECORD_AUDIO)
            }
        }
    }

    private fun startMicrophone() {
        val s = session ?: return
        if (micStreamer.start(s)) {
            micActive = true
            usbDualSense.setMicMutedLed(false)
            micBtn.text = tr("Mic ON")
        }
    }

    private fun toggleSound() {
        soundMuted = !soundMuted
        session?.setSoundMuted(soundMuted)
        soundBtn.text = if (soundMuted) tr("Muted") else tr("Sound")
    }

    private fun cycleTouchMode() {
        touchMode = when (touchMode) {
            TouchControlMode.HIDDEN -> TouchControlMode.GAMEPAD
            TouchControlMode.GAMEPAD -> TouchControlMode.TOUCHPAD_ONLY
            TouchControlMode.TOUCHPAD_ONLY -> TouchControlMode.HIDDEN
        }
        touchControlsView.mode = touchMode
        touchBtn.text = touchModeLabel(touchMode)
        updateTouchpadCapture()
        pushMergedControllerState()
    }

    private fun enterPipIfSupported() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)
        ) {
            val params = PictureInPictureParams.Builder()
                .setAspectRatio(Rational(16, 9))
                .build()
            enterPictureInPictureMode(params)
        } else {
            UiHelper.toast(this, tr("Picture-in-Picture is not supported on this device"))
        }
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (session != null && !userRequestedStop && !isFinishing) {
            enterPipIfSupported()
        }
    }

    override fun onPictureInPictureModeChanged(
        isInPictureInPictureMode: Boolean,
        newConfig: Configuration
    ) {
        super.onPictureInPictureModeChanged(isInPictureInPictureMode, newConfig)
        hudOverlay.visibility = if (!isInPictureInPictureMode && topMenuExpanded) View.VISIBLE else View.GONE
        menuHandleBtn.visibility = if (!isInPictureInPictureMode && !topMenuExpanded) View.VISIBLE else View.GONE
        applyHudVisibility()
        touchControlsView.visibility = if (isInPictureInPictureMode || touchMode == TouchControlMode.HIDDEN) {
            View.GONE
        } else {
            View.VISIBLE
        }
        applyPictureModeLayout()
    }

    private fun pushMergedControllerState() {
        val hw = controllerManager.buildControllerState()
        val stateToSend = if (touchMode != TouchControlMode.HIDDEN) {
            synchronized(controllerLock) {
                mergedControllerState.mergeFrom(hw, touchControlsView.currentState())
                mergedControllerState
            }
        } else {
            hw
        }
        session?.setControllerState(stateToSend)
    }

    override fun onResume() {
        super.onResume()
        applyHudVisibility()
        controllerManager.setStreamCallbacks(
            onState = { pushMergedControllerState() },
            onMicToggle = { mainHandler.post { toggleMicrophone() } }
        )
        controllerManager.start(enableMotionSensors = service.uiState.value.settings.motionEnabled)
    }

    override fun onPause() {
        super.onPause()
        if (!isInPictureInPictureMode) {
            controllerManager.setStreamCallbacks(null, null)
            controllerManager.stop()
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (keyboardDialog == null && controllerManager.dispatchKeyEvent(event)) {
            return true
        }
        if (event.keyCode == KeyEvent.KEYCODE_BACK && event.action == KeyEvent.ACTION_UP && keyboardDialog == null) {
            showQuickMenu()
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    override fun dispatchTouchEvent(ev: MotionEvent): Boolean {
        if (controllerManager.handleTouchpadOrMouseEvent(ev, captured = false)) {
            return true
        }
        return super.dispatchTouchEvent(ev)
    }

    override fun dispatchGenericMotionEvent(ev: MotionEvent): Boolean {
        if (controllerManager.dispatchGenericMotionEvent(ev)) {
            return true
        }
        return super.dispatchGenericMotionEvent(ev)
    }

    override fun surfaceCreated(holder: SurfaceHolder) {
        ioExecutor.execute { session?.setSurface(holder.surface) }
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
        ioExecutor.execute { session?.setSurface(holder.surface) }
    }

    override fun surfaceDestroyed(holder: SurfaceHolder) {
        if (userRequestedStop || isFinishing) return
        val s = session ?: return
        ioExecutor.execute { s.setSurface(null) }
    }

    private fun stopNativeSessionOnly(releaseLease: Boolean = false, powerOff: Boolean = false) {
        mainHandler.removeCallbacks(statsAndLeaseLoop)
        micStreamer.stop(session)
        micActive = false
        usbDualSense.detachClearEffects()
        val s = session
        session = null
        val shouldRelease = releaseLease && leaseReleased.compareAndSet(false, true)
        if (s == null && !shouldRelease && !powerOff) return

        // Stop audio + Chiaki immediately without waiting on ioExecutor (which may be in HTTP renew)
        s?.stop()
        Thread({
            try {
                s?.setSurface(null)
                s?.dispose()
                if (powerOff) {
                    service.requestPs5PowerOff()
                }
                if (shouldRelease) {
                    service.releaseSessionLease()
                }
            } catch (_: Exception) {
            }
        }, "OrbitStreamTeardown").start()
    }

    private fun disconnectAndFinish(powerOffPrompt: Boolean) {
        userRequestedStop = true
        val powerOff = powerOffPrompt && service.uiState.value.settings.powerOffOnStop
        stopNativeSessionOnly(releaseLease = true, powerOff = powerOff)
        finish()
    }

    override fun onDestroy() {
        userRequestedStop = true
        mainHandler.removeCallbacksAndMessages(null)
        controllerManager.stop()
        stopNativeSessionOnly(releaseLease = true, powerOff = false)
        ioExecutor.shutdownNow()
        super.onDestroy()
    }
}
