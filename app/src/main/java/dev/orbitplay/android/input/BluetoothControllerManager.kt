package dev.orbitplay.android.input

import android.content.Context
import android.graphics.Color
import android.hardware.BatteryState
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.input.InputManager
import android.hardware.lights.Light
import android.hardware.lights.LightState
import android.hardware.lights.LightsManager
import android.hardware.lights.LightsRequest
import android.os.*
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import dev.orbitplay.android.data.FaceButtonLayout
import dev.orbitplay.android.data.PlaybackSettings
import dev.orbitplay.android.data.RumbleStrength
import dev.orbitplay.android.lib.ControllerState
import dev.orbitplay.android.lib.ControllerTouch
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

enum class ControllerKind(val label: String) {
    DUALSENSE("PlayStation DualSense"),
    DUALSHOCK4("PlayStation DualShock 4"),
    XBOX("Xbox Controller"),
    SWITCH("Nintendo Switch Controller"),
    GENERIC("Bluetooth / USB Gamepad")
}

data class ControllerInfo(
    val deviceId: Int,
    val name: String,
    val vendorId: Int,
    val productId: Int,
    val kind: ControllerKind,
    val transport: String,
    val batteryPercent: Int?,
    val batteryCharging: Boolean,
    val hasRumble: Boolean,
    val hasDualRumble: Boolean,
    val hasControllerImu: Boolean
)

data class ControllerSnapshot(
    val connected: Boolean = false,
    val active: ControllerInfo? = null,
    val allControllers: List<ControllerInfo> = emptyList(),
    val leftX: Float = 0f,
    val leftY: Float = 0f,
    val rightX: Float = 0f,
    val rightY: Float = 0f,
    val l2: Float = 0f,
    val r2: Float = 0f,
    val pressedSlots: Set<String> = emptySet()
)

class BluetoothControllerManager(
    private val context: Context,
    val usbDualSense: DualSenseUsbManager
) : InputManager.InputDeviceListener, SensorEventListener {

    private val inputManager = context.getSystemService(Context.INPUT_SERVICE) as InputManager
    private val phoneSensors = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    private val tracker = OrientationTracker()
    private var settings = PlaybackSettings()
    private var activeDeviceId: Int? = null
    private var controllerSensorManager: SensorManager? = null
    private var lightsSession: LightsManager.LightsSession? = null
    private var lightsDeviceId: Int? = null
    private var usingControllerImu = false
    private var motionListening = false

    // Raw input state (normalized before button remapping)
    private val rawButtons = mutableSetOf<String>()
    private var touchpadButtonPressed = false
    private var relTouchId: UByte? = null
    private var relTouchX = ControllerState.TOUCHPAD_WIDTH.toFloat() * 0.5f
    private var relTouchY = ControllerState.TOUCHPAD_HEIGHT.toFloat() * 0.5f
    private var relTouchLastMs = 0L
    private var dpadAxisUp = false
    private var dpadAxisDown = false
    private var dpadAxisLeft = false
    private var dpadAxisRight = false
    private var rawLeftX = 0f
    private var rawLeftY = 0f
    private var rawRightX = 0f
    private var rawRightY = 0f
    private var rawL2 = 0f
    private var rawR2 = 0f
    private val activePadTouches = HashMap<Int, UByte>()
    private val controllerTouchPadState = ControllerState()
    private val cachedControllerState = ControllerState()
    private val cachedPadTouches = arrayOf(ControllerTouch(), ControllerTouch())

    private var stateCallback: ((ControllerState) -> Unit)? = null
    private var micToggleCallback: (() -> Unit)? = null
    private var lastMicPressed = false

    private val _snapshot = MutableStateFlow(ControllerSnapshot())
    val snapshot: StateFlow<ControllerSnapshot> = _snapshot.asStateFlow()

    private val mainHandler = Handler(Looper.getMainLooper())
    private var started = false

    fun updateSettings(newSettings: PlaybackSettings) {
        settings = newSettings
        emitState()
    }

    fun setStreamCallbacks(
        onState: ((ControllerState) -> Unit)?,
        onMicToggle: (() -> Unit)? = null
    ) {
        stateCallback = onState
        micToggleCallback = onMicToggle
    }

    fun start(enableMotionSensors: Boolean) {
        if (!started) {
            inputManager.registerInputDeviceListener(this, mainHandler)
            usbDualSense.start()
            started = true
        }
        refreshDevices()
        if (enableMotionSensors) {
            startMotion()
        } else {
            stopMotion()
        }
    }

    fun stop() {
        stopMotion()
        closeBtLights()
        if (started) {
            inputManager.unregisterInputDeviceListener(this)
            usbDualSense.stop()
            started = false
        }
    }

    fun startMotion() {
        stopMotion()
        val dev = activeDeviceId?.let { InputDevice.getDevice(it) }
        val mgr = if (Build.VERSION.SDK_INT >= 31 && dev != null) {
            findControllerSensorManager(dev) ?: run {
                usingControllerImu = false
                phoneSensors
            }
        } else {
            usingControllerImu = false
            phoneSensors
        }
        if (mgr != phoneSensors) {
            usingControllerImu = true
        }
        controllerSensorManager = mgr
        val gyro = mgr.getDefaultSensor(Sensor.TYPE_GYROSCOPE)
        val accel = mgr.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        if (gyro != null) mgr.registerListener(this, gyro, SensorManager.SENSOR_DELAY_GAME)
        if (accel != null) mgr.registerListener(this, accel, SensorManager.SENSOR_DELAY_GAME)
        motionListening = gyro != null || accel != null
    }

    private fun findControllerSensorManager(active: InputDevice): SensorManager? {
        if (Build.VERSION.SDK_INT < 31) return null
        val own = active.sensorManager
        if (own.getDefaultSensor(Sensor.TYPE_GYROSCOPE) != null) return own
        for (id in inputManager.inputDeviceIds) {
            val d = InputDevice.getDevice(id) ?: continue
            if (d.vendorId == active.vendorId && d.productId == active.productId) {
                val sm = d.sensorManager
                if (sm.getDefaultSensor(Sensor.TYPE_GYROSCOPE) != null) return sm
            }
        }
        return null
    }

    fun stopMotion() {
        if (motionListening) {
            try {
                controllerSensorManager?.unregisterListener(this)
            } catch (_: Exception) {
            }
            motionListening = false
        }
        controllerSensorManager = null
    }

    fun resetMotion() {
        tracker.reset()
        emitState()
    }

    fun refreshDevices() {
        val list = mutableListOf<ControllerInfo>()
        for (id in inputManager.inputDeviceIds) {
            val dev = InputDevice.getDevice(id) ?: continue
            if (!isGamepadDevice(dev)) continue
            list.add(buildInfo(dev))
        }
        val sorted = list.sortedByDescending { priorityScore(it) }
        val chosen = sorted.firstOrNull()
        val prevId = activeDeviceId
        activeDeviceId = chosen?.deviceId
        if (chosen?.deviceId != prevId) {
            clearInputs()
            if (motionListening) {
                startMotion()
            }
        }
        usbDualSense.scanAndAttach()
        publishSnapshot(sorted, chosen)
    }

    private fun isGamepadDevice(dev: InputDevice): Boolean {
        if (dev.isVirtual) return false
        val lower = dev.name.lowercase()
        if (lower.startsWith("uinput-") || (dev.vendorId == 0x0666 && dev.productId == 0x0888)) {
            return false
        }
        val src = dev.sources
        return (src and InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD ||
            (src and InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK
    }

    private fun isControllerTouchpadDevice(dev: InputDevice?): Boolean {
        dev ?: return false
        if (dev.isVirtual) return false
        if (isGamepadDevice(dev)) return true
        if (dev.vendorId == 0x054C) return true
        val lower = dev.name.lowercase()
        return "dualsense" in lower || "dualshock" in lower || "wireless controller" in lower
    }

    private fun detectKind(dev: InputDevice): ControllerKind {
        val vid = dev.vendorId
        val pid = dev.productId
        val name = dev.name.lowercase()
        if (vid == 0x054C) {
            return when (pid) {
                0x0CE6, 0x0DF2 -> ControllerKind.DUALSENSE
                0x05C4, 0x09CC -> ControllerKind.DUALSHOCK4
                else -> if ("dualsense" in name) ControllerKind.DUALSENSE else ControllerKind.DUALSHOCK4
            }
        }
        if (vid == 0x045E || "xbox" in name) return ControllerKind.XBOX
        if (vid == 0x057E || "nintendo" in name || "pro controller" in name || "joy-con" in name) {
            return ControllerKind.SWITCH
        }
        if ("dualsense" in name) return ControllerKind.DUALSENSE
        if ("dualshock" in name || "wireless controller" in name) return ControllerKind.DUALSHOCK4
        return ControllerKind.GENERIC
    }

    private fun priorityScore(info: ControllerInfo): Int = when (info.kind) {
        ControllerKind.DUALSENSE -> 500
        ControllerKind.DUALSHOCK4 -> 400
        ControllerKind.XBOX -> 300
        ControllerKind.SWITCH -> 200
        ControllerKind.GENERIC -> 100
    } + if (info.transport == "USB") 10 else 0

    private fun buildInfo(dev: InputDevice): ControllerInfo {
        val kind = detectKind(dev)
        val isExternal = if (Build.VERSION.SDK_INT >= 29) dev.isExternal else true
        val descriptor = dev.descriptor.lowercase()
        val isUsb = usbDualSense.usbConnected.value && kind == ControllerKind.DUALSENSE ||
            "usb" in descriptor ||
            (dev.vendorId == 0x054C && dev.motionRanges.any { it.axis == MotionEvent.AXIS_LTRIGGER } && !isExternal)

        var batteryPct: Int? = null
        var charging = false
        if (Build.VERSION.SDK_INT >= 31) {
            val bs = dev.batteryState
            if (bs.isPresent && !bs.capacity.isNaN()) {
                batteryPct = (bs.capacity * 100f).roundToInt().coerceIn(0, 100)
                charging = bs.status == BatteryState.STATUS_CHARGING ||
                    bs.status == BatteryState.STATUS_FULL
            }
        }

        val (hasRumble, hasDual) = if (Build.VERSION.SDK_INT >= 31) {
            val vm = dev.vibratorManager
            val ids = vm.vibratorIds
            Pair(ids.isNotEmpty() || (kind == ControllerKind.DUALSENSE && usbDualSense.usbConnected.value), ids.size >= 2)
        } else {
            @Suppress("DEPRECATION")
            val has = dev.vibrator.hasVibrator() || (kind == ControllerKind.DUALSENSE && usbDualSense.usbConnected.value)
            Pair(has, false)
        }

        val hasImu = if (Build.VERSION.SDK_INT >= 31) {
            findControllerSensorManager(dev) != null
        } else {
            false
        }

        return ControllerInfo(
            deviceId = dev.id,
            name = dev.name.ifBlank { kind.label },
            vendorId = dev.vendorId,
            productId = dev.productId,
            kind = kind,
            transport = if (isUsb) "USB" else "Bluetooth",
            batteryPercent = batteryPct,
            batteryCharging = charging,
            hasRumble = hasRumble,
            hasDualRumble = hasDual,
            hasControllerImu = hasImu
        )
    }

    private fun clearInputs() {
        rawButtons.clear()
        touchpadButtonPressed = false
        relTouchId = null
        dpadAxisUp = false
        dpadAxisDown = false
        dpadAxisLeft = false
        dpadAxisRight = false
        rawLeftX = 0f
        rawLeftY = 0f
        rawRightX = 0f
        rawRightY = 0f
        rawL2 = 0f
        rawR2 = 0f
        activePadTouches.clear()
        for (t in controllerTouchPadState.touches) t.id = -1
        publishSnapshot(_snapshot.value.allControllers, _snapshot.value.allControllers.firstOrNull { it.deviceId == activeDeviceId })
    }

    override fun onInputDeviceAdded(deviceId: Int) = refreshDevices()
    override fun onInputDeviceRemoved(deviceId: Int) = refreshDevices()
    override fun onInputDeviceChanged(deviceId: Int) = refreshDevices()

    override fun onSensorChanged(event: SensorEvent) {
        if (!settings.motionEnabled) return
        when (event.sensor.type) {
            Sensor.TYPE_ACCELEROMETER -> {
                // Convert m/s^2 -> g, mapping Android landscape/controller coords to PlayStation DualSense
                val g = SensorManager.STANDARD_GRAVITY
                if (usingControllerImu) {
                    tracker.updateAccel(event.values[0] / g, event.values[1] / g, event.values[2] / g)
                } else {
                    // Phone held in landscape (left edge = home/speaker right): +X up->right, +Y->+Z
                    tracker.updateAccel(event.values[1] / g, event.values[0] / g, event.values[2] / g)
                }
            }
            Sensor.TYPE_GYROSCOPE -> {
                if (usingControllerImu) {
                    tracker.updateGyro(event.values[0], event.values[1], event.values[2], event.timestamp)
                } else {
                    tracker.updateGyro(event.values[1], event.values[0], event.values[2], event.timestamp)
                }
                emitState()
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}

    fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val dev = event.device ?: return false
        val isTouchpadClick = (event.scanCode == 272 || event.scanCode == 276 || event.keyCode == KeyEvent.KEYCODE_BUTTON_1) &&
            isControllerTouchpadDevice(dev)
        if (!isGamepadDevice(dev) && !isTouchpadClick) return false
        if (activeDeviceId == null) {
            refreshDevices()
        }
        if (isGamepadDevice(dev) && dev.id != activeDeviceId) {
            // Switch active device automatically if another controller is actively pressed
            activeDeviceId = dev.id
        }

        val slot = keyCodeToSlot(event.keyCode, event.scanCode, dev) ?: return false
        if (event.repeatCount > 0) return true
        when (event.action) {
            KeyEvent.ACTION_DOWN -> rawButtons.add(slot)
            KeyEvent.ACTION_UP -> rawButtons.remove(slot)
            else -> return false
        }
        emitState()
        return true
    }

    private fun isControllerPointerSource(source: Int): Boolean {
        if ((source and InputDevice.SOURCE_TOUCHSCREEN) == InputDevice.SOURCE_TOUCHSCREEN) {
            // Distinguish genuine finger touchscreen vs external gamepad touchpad
            return (source and InputDevice.SOURCE_TOUCHPAD) == InputDevice.SOURCE_TOUCHPAD
        }
        return (source and InputDevice.SOURCE_TOUCHPAD) == InputDevice.SOURCE_TOUCHPAD ||
            (source and InputDevice.SOURCE_MOUSE_RELATIVE) == InputDevice.SOURCE_MOUSE_RELATIVE ||
            (source and InputDevice.SOURCE_MOUSE) == InputDevice.SOURCE_MOUSE
    }

    fun handleTouchpadOrMouseEvent(event: MotionEvent, captured: Boolean): Boolean {
        val dev = event.device ?: return false
        if (!isControllerTouchpadDevice(dev)) return false
        if (!captured && !isControllerPointerSource(event.source)) return false
        handleControllerTouchpad(event, captured)
        return true
    }

    fun dispatchGenericMotionEvent(event: MotionEvent): Boolean {
        val dev = event.device ?: return false
        if (isControllerPointerSource(event.source) && isControllerTouchpadDevice(dev)) {
            handleControllerTouchpad(event, captured = false)
            return true
        }
        if (!isGamepadDevice(dev)) return false
        if (activeDeviceId == null) {
            refreshDevices()
        }
        if (dev.id != activeDeviceId && (abs(event.getAxisValue(MotionEvent.AXIS_X)) > 0.25f ||
                abs(event.getAxisValue(MotionEvent.AXIS_Y)) > 0.25f ||
                abs(event.getAxisValue(MotionEvent.AXIS_Z)) > 0.25f ||
                abs(event.getAxisValue(MotionEvent.AXIS_RZ)) > 0.25f)
        ) {
            activeDeviceId = dev.id
        }

        val lxRaw = event.getAxisValue(MotionEvent.AXIS_X)
        val lyRaw = event.getAxisValue(MotionEvent.AXIS_Y)
        applyLeftDeadzone(lxRaw, lyRaw)

        // Standard right stick is Z / RZ; fallback to RX / RY for Xbox/some Android mappings
        val hasZ = dev.getMotionRange(MotionEvent.AXIS_Z, event.source) != null
        val hasRZ = dev.getMotionRange(MotionEvent.AXIS_RZ, event.source) != null
        val rxRaw = if (hasZ) event.getAxisValue(MotionEvent.AXIS_Z) else event.getAxisValue(MotionEvent.AXIS_RX)
        val ryRaw = if (hasRZ) event.getAxisValue(MotionEvent.AXIS_RZ) else event.getAxisValue(MotionEvent.AXIS_RY)
        applyRightDeadzone(rxRaw, ryRaw)

        val lt = maxOf(
            event.getAxisValue(MotionEvent.AXIS_LTRIGGER),
            event.getAxisValue(MotionEvent.AXIS_BRAKE)
        ).coerceIn(0f, 1f)
        val rt = maxOf(
            event.getAxisValue(MotionEvent.AXIS_RTRIGGER),
            event.getAxisValue(MotionEvent.AXIS_GAS)
        ).coerceIn(0f, 1f)
        rawL2 = if (lt > 0.04f) lt else 0f
        rawR2 = if (rt > 0.04f) rt else 0f

        val hatX = event.getAxisValue(MotionEvent.AXIS_HAT_X)
        val hatY = event.getAxisValue(MotionEvent.AXIS_HAT_Y)
        dpadAxisLeft = hatX < -0.5f
        dpadAxisRight = hatX > 0.5f
        dpadAxisUp = hatY < -0.5f
        dpadAxisDown = hatY > 0.5f

        emitState()
        return true
    }

    private fun handleControllerTouchpad(event: MotionEvent, captured: Boolean) {
        val isPrimaryDown = (event.buttonState and MotionEvent.BUTTON_PRIMARY) == MotionEvent.BUTTON_PRIMARY ||
            (event.actionMasked == MotionEvent.ACTION_BUTTON_PRESS && event.actionButton == MotionEvent.BUTTON_PRIMARY)
        if (event.actionMasked == MotionEvent.ACTION_BUTTON_PRESS && event.actionButton == MotionEvent.BUTTON_PRIMARY) {
            touchpadButtonPressed = true
        } else if (event.actionMasked == MotionEvent.ACTION_BUTTON_RELEASE && event.actionButton == MotionEvent.BUTTON_PRIMARY) {
            touchpadButtonPressed = false
        } else if ((event.source and InputDevice.SOURCE_MOUSE) == InputDevice.SOURCE_MOUSE && !captured) {
            touchpadButtonPressed = isPrimaryDown
        }

        val isRelative = captured &&
            ((event.source and InputDevice.SOURCE_MOUSE_RELATIVE) == InputDevice.SOURCE_MOUSE_RELATIVE ||
                event.device?.getMotionRange(MotionEvent.AXIS_X, event.source) == null)

        if (isRelative) {
            val now = System.currentTimeMillis()
            if (relTouchId == null || now - relTouchLastMs > 350L) {
                relTouchId?.let { controllerTouchPadState.stopTouch(it) }
                relTouchX = ControllerState.TOUCHPAD_WIDTH.toFloat() * 0.5f
                relTouchY = ControllerState.TOUCHPAD_HEIGHT.toFloat() * 0.5f
                relTouchId = controllerTouchPadState.startTouch(
                    relTouchX.roundToInt().toUShort(),
                    relTouchY.roundToInt().toUShort()
                )
            }
            relTouchLastMs = now
            val dx = event.getAxisValue(MotionEvent.AXIS_RELATIVE_X).takeIf { it != 0f } ?: event.getX()
            val dy = event.getAxisValue(MotionEvent.AXIS_RELATIVE_Y).takeIf { it != 0f } ?: event.getY()
            relTouchX = (relTouchX + dx * 2.5f).coerceIn(0f, ControllerState.TOUCHPAD_WIDTH.toFloat())
            relTouchY = (relTouchY + dy * 2.5f).coerceIn(0f, ControllerState.TOUCHPAD_HEIGHT.toFloat())
            relTouchId?.let { tid ->
                controllerTouchPadState.setTouchPos(
                    tid,
                    relTouchX.roundToInt().toUShort(),
                    relTouchY.roundToInt().toUShort()
                )
            }
            if (event.actionMasked == MotionEvent.ACTION_UP ||
                event.actionMasked == MotionEvent.ACTION_HOVER_EXIT ||
                event.actionMasked == MotionEvent.ACTION_CANCEL
            ) {
                relTouchId?.let { controllerTouchPadState.stopTouch(it) }
                relTouchId = null
            }
            emitState()
            return
        }

        val rangeX = event.device?.getMotionRange(MotionEvent.AXIS_X, event.source)
        val rangeY = event.device?.getMotionRange(MotionEvent.AXIS_Y, event.source)
        val minX = rangeX?.min ?: 0f
        val spanX = ((rangeX?.max ?: 1920f) - minX).coerceAtLeast(1f)
        val minY = rangeY?.min ?: 0f
        val spanY = ((rangeY?.max ?: 942f) - minY).coerceAtLeast(1f)

        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN, MotionEvent.ACTION_HOVER_ENTER -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                val x = (((event.getX(idx) - minX) / spanX) * ControllerState.TOUCHPAD_WIDTH.toFloat()).roundToInt()
                    .coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                val y = (((event.getY(idx) - minY) / spanY) * ControllerState.TOUCHPAD_HEIGHT.toFloat()).roundToInt()
                    .coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                if (!activePadTouches.containsKey(pid)) {
                    controllerTouchPadState.startTouch(x, y)?.let { tid ->
                        activePadTouches[pid] = tid
                    }
                }
            }
            MotionEvent.ACTION_MOVE, MotionEvent.ACTION_HOVER_MOVE -> {
                for (i in 0 until event.pointerCount) {
                    val pid = event.getPointerId(i)
                    val x = (((event.getX(i) - minX) / spanX) * ControllerState.TOUCHPAD_WIDTH.toFloat()).roundToInt()
                        .coerceIn(0, ControllerState.TOUCHPAD_WIDTH.toInt()).toUShort()
                    val y = (((event.getY(i) - minY) / spanY) * ControllerState.TOUCHPAD_HEIGHT.toFloat()).roundToInt()
                        .coerceIn(0, ControllerState.TOUCHPAD_HEIGHT.toInt()).toUShort()
                    val tid = activePadTouches[pid] ?: controllerTouchPadState.startTouch(x, y)?.also {
                        activePadTouches[pid] = it
                    } ?: continue
                    controllerTouchPadState.setTouchPos(tid, x, y)
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP, MotionEvent.ACTION_HOVER_EXIT -> {
                val idx = event.actionIndex
                val pid = event.getPointerId(idx)
                activePadTouches.remove(pid)?.let { controllerTouchPadState.stopTouch(it) }
            }
            MotionEvent.ACTION_CANCEL -> {
                activePadTouches.values.forEach { controllerTouchPadState.stopTouch(it) }
                activePadTouches.clear()
                touchpadButtonPressed = false
            }
        }
        emitState()
    }

    private fun effectiveFaceLayout(kind: ControllerKind?): FaceButtonLayout = when (settings.faceButtonLayout) {
        FaceButtonLayout.AUTO -> when (kind) {
            ControllerKind.SWITCH -> FaceButtonLayout.NINTENDO
            ControllerKind.XBOX -> FaceButtonLayout.XBOX
            else -> FaceButtonLayout.PLAYSTATION
        }
        else -> settings.faceButtonLayout
    }

    private fun keyCodeToSlot(keyCode: Int, scanCode: Int, dev: InputDevice): String? {
        val kind = detectKind(dev)
        val layout = effectiveFaceLayout(kind)
        // On Android, Switch controllers sometimes swap A/B and X/Y labels relative to physical positions
        val swapSwitchFace = layout == FaceButtonLayout.NINTENDO && kind == ControllerKind.SWITCH
        return when (keyCode) {
            KeyEvent.KEYCODE_BUTTON_A -> if (swapSwitchFace) "east" else "south"
            KeyEvent.KEYCODE_BUTTON_B -> if (swapSwitchFace) "south" else "east"
            KeyEvent.KEYCODE_BUTTON_X -> if (swapSwitchFace) "north" else "west"
            KeyEvent.KEYCODE_BUTTON_Y -> if (swapSwitchFace) "west" else "north"
            KeyEvent.KEYCODE_DPAD_UP -> "dpad_up"
            KeyEvent.KEYCODE_DPAD_DOWN -> "dpad_down"
            KeyEvent.KEYCODE_DPAD_LEFT -> "dpad_left"
            KeyEvent.KEYCODE_DPAD_RIGHT -> "dpad_right"
            KeyEvent.KEYCODE_BUTTON_L1 -> "left_shoulder"
            KeyEvent.KEYCODE_BUTTON_R1 -> "right_shoulder"
            KeyEvent.KEYCODE_BUTTON_L2 -> "left_trigger"
            KeyEvent.KEYCODE_BUTTON_R2 -> "right_trigger"
            KeyEvent.KEYCODE_BUTTON_THUMBL -> "left_stick"
            KeyEvent.KEYCODE_BUTTON_THUMBR -> "right_stick"
            KeyEvent.KEYCODE_BUTTON_START, KeyEvent.KEYCODE_MENU -> "start"
            KeyEvent.KEYCODE_BUTTON_SELECT, KeyEvent.KEYCODE_BACK -> "back"
            KeyEvent.KEYCODE_BUTTON_MODE -> "guide"
            KeyEvent.KEYCODE_MUTE, KeyEvent.KEYCODE_VOLUME_MUTE, KeyEvent.KEYCODE_MEDIA_RECORD -> "misc1"
            else -> {
                if (Build.VERSION.SDK_INT >= 34 && keyCode == KeyEvent.KEYCODE_BUTTON_16) {
                    "touchpad"
                } else if (keyCode == KeyEvent.KEYCODE_BUTTON_Z || scanCode == 0x13d || scanCode == 317) {
                    null
                } else if (scanCode == 0x114 || scanCode == 272 || keyCode == KeyEvent.KEYCODE_BUTTON_1) {
                    // Android often maps DualSense touchpad click to BTN_LEFT / BUTTON_1 or KEYCODE_BUTTON_16
                    if (kind == ControllerKind.DUALSENSE || kind == ControllerKind.DUALSHOCK4) "touchpad" else null
                } else {
                    null
                }
            }
        }
    }

    private fun applyLeftDeadzone(x: Float, y: Float, dz: Float = 0.08f) {
        val mag = hypot(x, y)
        if (mag < dz) {
            rawLeftX = 0f
            rawLeftY = 0f
            return
        }
        val factor = ((mag.coerceAtMost(1f) - dz) / (1f - dz)) / mag
        rawLeftX = (x * factor).coerceIn(-1f, 1f)
        rawLeftY = (y * factor).coerceIn(-1f, 1f)
    }

    private fun applyRightDeadzone(x: Float, y: Float, dz: Float = 0.08f) {
        val mag = hypot(x, y)
        if (mag < dz) {
            rawRightX = 0f
            rawRightY = 0f
            return
        }
        val factor = ((mag.coerceAtMost(1f) - dz) / (1f - dz)) / mag
        rawRightX = (x * factor).coerceIn(-1f, 1f)
        rawRightY = (y * factor).coerceIn(-1f, 1f)
    }

    private fun activeSlots(): Set<String> {
        val all = HashSet<String>(rawButtons)
        if (touchpadButtonPressed) all.add("touchpad")
        if (dpadAxisUp) all.add("dpad_up")
        if (dpadAxisDown) all.add("dpad_down")
        if (dpadAxisLeft) all.add("dpad_left")
        if (dpadAxisRight) all.add("dpad_right")
        if (rawL2 > 0.25f) all.add("left_trigger")
        if (rawR2 > 0.25f) all.add("right_trigger")
        return all
    }

    fun buildControllerState(): ControllerState {
        var mask = 0U
        var digitalL2 = false
        var digitalR2 = false
        var micPressed = false

        val mapping = settings.padMapping
        fun applySlot(slot: String) {
            when (mapping[slot]) {
                "cross" -> mask = mask or ControllerState.BUTTON_CROSS
                "circle" -> mask = mask or ControllerState.BUTTON_MOON
                "square" -> mask = mask or ControllerState.BUTTON_BOX
                "triangle" -> mask = mask or ControllerState.BUTTON_PYRAMID
                "up" -> mask = mask or ControllerState.BUTTON_DPAD_UP
                "down" -> mask = mask or ControllerState.BUTTON_DPAD_DOWN
                "left" -> mask = mask or ControllerState.BUTTON_DPAD_LEFT
                "right" -> mask = mask or ControllerState.BUTTON_DPAD_RIGHT
                "l1" -> mask = mask or ControllerState.BUTTON_L1
                "r1" -> mask = mask or ControllerState.BUTTON_R1
                "l2" -> digitalL2 = true
                "r2" -> digitalR2 = true
                "l3" -> mask = mask or ControllerState.BUTTON_L3
                "r3" -> mask = mask or ControllerState.BUTTON_R3
                "options" -> mask = mask or ControllerState.BUTTON_OPTIONS
                "create" -> mask = mask or ControllerState.BUTTON_SHARE
                "ps" -> mask = mask or ControllerState.BUTTON_PS
                "touchpad" -> mask = mask or ControllerState.BUTTON_TOUCHPAD
                "mic" -> micPressed = true
            }
        }
        for (slot in rawButtons) {
            applySlot(slot)
        }
        if (touchpadButtonPressed && "touchpad" !in rawButtons) applySlot("touchpad")
        if (dpadAxisUp && "dpad_up" !in rawButtons) applySlot("dpad_up")
        if (dpadAxisDown && "dpad_down" !in rawButtons) applySlot("dpad_down")
        if (dpadAxisLeft && "dpad_left" !in rawButtons) applySlot("dpad_left")
        if (dpadAxisRight && "dpad_right" !in rawButtons) applySlot("dpad_right")
        if (rawL2 > 0.25f && "left_trigger" !in rawButtons) applySlot("left_trigger")
        if (rawR2 > 0.25f && "right_trigger" !in rawButtons) applySlot("right_trigger")

        if (micPressed && !lastMicPressed) {
            micToggleCallback?.invoke()
        }
        lastMicPressed = micPressed

        val l2Val = maxOf(
            if (mapping["left_trigger"] == "l2") rawL2 else 0f,
            if (digitalL2) 1f else 0f
        )
        val r2Val = maxOf(
            if (mapping["right_trigger"] == "r2") rawR2 else 0f,
            if (digitalR2) 1f else 0f
        )

        val motion = tracker.snapshot()
        val srcTouches = controllerTouchPadState.touches
        for (i in 0 until minOf(cachedPadTouches.size, srcTouches.size)) {
            cachedPadTouches[i].x = srcTouches[i].x
            cachedPadTouches[i].y = srcTouches[i].y
            cachedPadTouches[i].id = srcTouches[i].id
        }
        return cachedControllerState.apply {
            buttons = mask
            l2State = (l2Val * 255f).roundToInt().coerceIn(0, 255).toUByte()
            r2State = (r2Val * 255f).roundToInt().coerceIn(0, 255).toUByte()
            leftX = (rawLeftX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
            leftY = (rawLeftY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
            rightX = (rawRightX * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
            rightY = (rawRightY * 32767f).roundToInt().coerceIn(-32767, 32767).toShort()
            touches = cachedPadTouches
            gyroX = motion.gyroX
            gyroY = motion.gyroY
            gyroZ = motion.gyroZ
            accelX = motion.accelX
            accelY = motion.accelY
            accelZ = motion.accelZ
            orientX = motion.orientX
            orientY = motion.orientY
            orientZ = motion.orientZ
            orientW = motion.orientW
        }
    }

    private fun emitState() {
        if (_snapshot.subscriptionCount.value > 0) {
            val currentList = _snapshot.value.allControllers
            val activeInfo = currentList.firstOrNull { it.deviceId == activeDeviceId }
            publishSnapshot(currentList, activeInfo)
        }
        stateCallback?.invoke(buildControllerState())
    }

    private fun publishSnapshot(list: List<ControllerInfo>, active: ControllerInfo?) {
        _snapshot.value = ControllerSnapshot(
            connected = active != null,
            active = active,
            allControllers = list,
            leftX = rawLeftX,
            leftY = rawLeftY,
            rightX = rawRightX,
            rightY = rawRightY,
            l2 = rawL2,
            r2 = rawR2,
            pressedSlots = activeSlots()
        )
    }

    fun handleRumble(left16: Int, right16: Int, source: Int) {
        val strength = settings.rumbleStrength
        if (strength == RumbleStrength.OFF) return
        if (source != 0 && !settings.hapticsEnabled) return

        // Prefer USB DualSense HID report when attached
        if (usbDualSense.usbConnected.value) {
            usbDualSense.setRumble(left16, right16, strength, source, settings.hapticsEnabled)
        }

        val dev = activeDeviceId?.let { InputDevice.getDevice(it) }
        val factor = strength.scale
        val leftAmp: Int = ((left16 ushr 8).toFloat() * factor).roundToInt().coerceIn(0, 255)
        val rightAmp: Int = ((right16 ushr 8).toFloat() * factor).roundToInt().coerceIn(0, 255)

        if (dev != null) {
            if (Build.VERSION.SDK_INT >= 31) {
                val vm = dev.vibratorManager
                val ids = vm.vibratorIds
                if (ids.isNotEmpty()) {
                    try {
                        val combined = CombinedVibration.startParallel()
                        if (ids.size >= 2) {
                            combined.addVibrator(ids[0], oneShotEffect(leftAmp, 120))
                            combined.addVibrator(ids[1], oneShotEffect(rightAmp, 120))
                        } else {
                            combined.addVibrator(ids[0], oneShotEffect(maxOf(leftAmp, rightAmp), 120))
                        }
                        vm.vibrate(combined.combine())
                        return
                    } catch (_: Exception) {
                    }
                }
            } else {
                @Suppress("DEPRECATION")
                val v = dev.vibrator
                if (v.hasVibrator()) {
                    vibrateLegacy(v, maxOf(leftAmp, rightAmp), 120)
                    return
                }
            }
        }
    }

    private fun oneShotEffect(amplitude: Int, durationMs: Long): VibrationEffect {
        if (amplitude <= 0) {
            return VibrationEffect.createOneShot(1L, 1)
        }
        return VibrationEffect.createOneShot(durationMs, amplitude.coerceIn(1, 255))
    }

    private fun vibrateLegacy(v: Vibrator, amp: Int, ms: Long) {
        if (amp <= 0) {
            v.cancel()
            return
        }
        v.vibrate(VibrationEffect.createOneShot(ms, amp.coerceIn(1, 255)))
    }

    fun setLedColor(r: Int, g: Int, b: Int) {
        if (usbDualSense.usbConnected.value) {
            usbDualSense.setLedColor(r, g, b)
        }
        if (Build.VERSION.SDK_INT >= 31) {
            val dev = activeDeviceId?.let { InputDevice.getDevice(it) } ?: return
            val lm = dev.lightsManager
            val rgbLights = lm.lights.filter {
                it.type == Light.LIGHT_TYPE_INPUT || it.hasRgbControl()
            }
            if (rgbLights.isEmpty()) return
            try {
                if (lightsSession == null || lightsDeviceId != dev.id) {
                    closeBtLights()
                    lightsSession = lm.openSession()
                    lightsDeviceId = dev.id
                }
                val builder = LightsRequest.Builder()
                val lightState = LightState.Builder().setColor(Color.rgb(r and 0xFF, g and 0xFF, b and 0xFF)).build()
                for (l in rgbLights) {
                    builder.addLight(l, lightState)
                }
                lightsSession?.requestLights(builder.build())
            } catch (_: Exception) {
            }
        }
    }

    private fun closeBtLights() {
        if (Build.VERSION.SDK_INT >= 31) {
            try {
                lightsSession?.close()
            } catch (_: Exception) {
            }
            lightsSession = null
            lightsDeviceId = null
        }
    }

    fun testRumble() {
        handleRumble(left16 = 0xB000, right16 = 0x7000, source = 0)
    }
}
