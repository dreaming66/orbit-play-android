package dev.orbitplay.android.lib

import android.os.Parcelable
import android.util.Log
import android.view.Surface
import kotlinx.parcelize.Parcelize
import java.net.InetSocketAddress
import kotlin.math.abs

enum class Target(val value: Int) {
    PS4_UNKNOWN(0),
    PS4_8(800),
    PS4_9(900),
    PS4_10(1000),
    PS5_UNKNOWN(1000000),
    PS5_1(1000100);

    companion object {
        @JvmStatic
        fun fromValue(value: Int) = entries.firstOrNull { it.value == value } ?: PS4_10
    }

    val isPS5 get() = value >= PS5_UNKNOWN.value
}

enum class VideoResolutionPreset(val value: Int) {
    RES_360P(1),
    RES_540P(2),
    RES_720P(3),
    RES_1080P(4)
}

enum class VideoFPSPreset(val value: Int) {
    FPS_30(30),
    FPS_60(60)
}

enum class Codec(val value: Int) {
    CODEC_H264(0),
    CODEC_H265(1),
    CODEC_H265_HDR(2)
}

@Parcelize
data class ConnectVideoProfile(
    val width: Int,
    val height: Int,
    val maxFPS: Int,
    val bitrate: Int,
    val codec: Codec
) : Parcelable {
    companion object {
        fun preset(resolutionPreset: VideoResolutionPreset, fpsPreset: VideoFPSPreset, codec: Codec) =
            ChiakiNative.videoProfilePreset(resolutionPreset.value, fpsPreset.value, codec)
    }
}

@Parcelize
data class ConnectInfo(
    val ps5: Boolean,
    val host: String,
    val registKey: ByteArray,
    val morning: ByteArray,
    val videoProfile: ConnectVideoProfile,
    val enableKeyboard: Boolean = true,
    val enableDualsense: Boolean = true,
    val disableAudio: Boolean = false,
    val disableVideo: Boolean = false,
    val packetLossMax: Double = 0.05,
    val enableIdrOnFecFailure: Boolean = true,
    val autoRegist: Boolean = false,
    val psnAccountId: ByteArray? = null,
    val hardwareDecoding: Boolean = true,
    val mtuMax: Int = 0,
    val avReorderTimeoutUs: Int = 0
) : Parcelable

internal class ChiakiNative {
    data class CreateResult(var errorCode: Int, var ptr: Long)

    companion object {
        init {
            System.loadLibrary("chiaki-jni")
        }

        @JvmStatic external fun errorCodeToString(value: Int): String
        @JvmStatic external fun quitReasonToString(value: Int): String
        @JvmStatic external fun quitReasonIsError(value: Int): Boolean
        @JvmStatic external fun videoProfilePreset(resolutionPreset: Int, fpsPreset: Int, codec: Codec): ConnectVideoProfile
        @JvmStatic external fun sessionCreate(result: CreateResult, connectInfo: ConnectInfo, logFile: String?, logVerbose: Boolean, javaSession: Session)
        @JvmStatic external fun sessionFree(ptr: Long)
        @JvmStatic external fun sessionStart(ptr: Long): Int
        @JvmStatic external fun sessionStop(ptr: Long): Int
        @JvmStatic external fun sessionJoin(ptr: Long): Int
        @JvmStatic external fun sessionSetSurface(ptr: Long, surface: Surface?)
        @JvmStatic external fun sessionSetSoundMuted(ptr: Long, muted: Boolean)
        @JvmStatic external fun sessionSetUsbHapticsPcmEnabled(ptr: Long, enabled: Boolean)
        @JvmStatic external fun sessionConnectMicrophone(ptr: Long): Int
        @JvmStatic external fun sessionToggleMicrophone(ptr: Long, muted: Boolean): Int
        @JvmStatic external fun sessionSendMicPcm(ptr: Long, pcm: ShortArray, count: Int)
        @JvmStatic external fun sessionKeyboardSetText(ptr: Long, text: String): Int
        @JvmStatic external fun sessionKeyboardAccept(ptr: Long): Int
        @JvmStatic external fun sessionKeyboardReject(ptr: Long): Int
        @JvmStatic external fun sessionGoHome(ptr: Long): Int
        @JvmStatic external fun sessionGotoBed(ptr: Long): Int
        @JvmStatic external fun sessionRequestIdr(ptr: Long): Int
        @JvmStatic external fun sessionGetVideoStats(ptr: Long, outArray: DoubleArray)
        @JvmStatic external fun sessionSetControllerState(ptr: Long, controllerState: ControllerState)
        @JvmStatic external fun sessionSetLoginPin(ptr: Long, pin: String)
        @JvmStatic external fun discoveryServiceCreate(result: CreateResult, options: DiscoveryServiceOptions, javaService: DiscoveryService)
        @JvmStatic external fun discoveryServiceFree(ptr: Long)
        @JvmStatic external fun discoveryServiceWakeup(ptr: Long, host: String, userCredential: Long, ps5: Boolean): Int
        @JvmStatic external fun registStart(result: CreateResult, registInfo: RegistInfo, javaLog: ChiakiLog, javaRegist: Regist)
        @JvmStatic external fun registStop(ptr: Long)
        @JvmStatic external fun registFree(ptr: Long)
    }
}

class ErrorCode(val value: Int) {
    override fun toString() = ChiakiNative.errorCodeToString(value)
    val isSuccess = value == 0
}

class ChiakiLog(val levelMask: Int, val callback: (level: Int, text: String) -> Unit) {
    companion object {
        fun formatLog(level: Int, text: String) =
            "[${
                when (level) {
                    Level.DEBUG.value -> "D"
                    Level.VERBOSE.value -> "V"
                    Level.INFO.value -> "I"
                    Level.WARNING.value -> "W"
                    Level.ERROR.value -> "E"
                    else -> "?"
                }
            }] $text"
    }

    enum class Level(val value: Int) {
        DEBUG(1 shl 4),
        VERBOSE(1 shl 3),
        INFO(1 shl 2),
        WARNING(1 shl 1),
        ERROR(1 shl 0),
        ALL(0.inv())
    }

    private fun log(level: Int, text: String) {
        callback(level, text)
    }

    fun d(text: String) = log(Level.DEBUG.value, text)
    fun v(text: String) = log(Level.VERBOSE.value, text)
    fun i(text: String) = log(Level.INFO.value, text)
    fun w(text: String) = log(Level.WARNING.value, text)
    fun e(text: String) = log(Level.ERROR.value, text)
}

private fun maxAbs(a: Short, b: Short) = if (abs(a.toInt()) > abs(b.toInt())) a else b

data class ControllerTouch(
    var x: UShort = 0U,
    var y: UShort = 0U,
    var id: Byte = -1
)

data class ControllerState(
    var buttons: UInt = 0U,
    var l2State: UByte = 0U,
    var r2State: UByte = 0U,
    var leftX: Short = 0,
    var leftY: Short = 0,
    var rightX: Short = 0,
    var rightY: Short = 0,
    private var touchIdNext: UByte = 0U,
    var touches: Array<ControllerTouch> = arrayOf(ControllerTouch(), ControllerTouch()),
    var gyroX: Float = 0.0f,
    var gyroY: Float = 0.0f,
    var gyroZ: Float = 0.0f,
    var accelX: Float = 0.0f,
    var accelY: Float = 1.0f,
    var accelZ: Float = 0.0f,
    var orientX: Float = 0.0f,
    var orientY: Float = 0.0f,
    var orientZ: Float = 0.0f,
    var orientW: Float = 1.0f
) {
    companion object {
        val BUTTON_CROSS = (1 shl 0).toUInt()
        val BUTTON_MOON = (1 shl 1).toUInt()
        val BUTTON_BOX = (1 shl 2).toUInt()
        val BUTTON_PYRAMID = (1 shl 3).toUInt()
        val BUTTON_DPAD_LEFT = (1 shl 4).toUInt()
        val BUTTON_DPAD_RIGHT = (1 shl 5).toUInt()
        val BUTTON_DPAD_UP = (1 shl 6).toUInt()
        val BUTTON_DPAD_DOWN = (1 shl 7).toUInt()
        val BUTTON_L1 = (1 shl 8).toUInt()
        val BUTTON_R1 = (1 shl 9).toUInt()
        val BUTTON_L3 = (1 shl 10).toUInt()
        val BUTTON_R3 = (1 shl 11).toUInt()
        val BUTTON_OPTIONS = (1 shl 12).toUInt()
        val BUTTON_SHARE = (1 shl 13).toUInt()
        val BUTTON_TOUCHPAD = (1 shl 14).toUInt()
        val BUTTON_PS = (1 shl 15).toUInt()
        val TOUCHPAD_WIDTH: UShort = 1920U
        val TOUCHPAD_HEIGHT: UShort = 942U
    }

    fun mergeFrom(a: ControllerState, b: ControllerState) {
        buttons = a.buttons or b.buttons
        l2State = maxOf(a.l2State, b.l2State)
        r2State = maxOf(a.r2State, b.r2State)
        leftX = maxAbs(a.leftX, b.leftX)
        leftY = maxAbs(a.leftY, b.leftY)
        rightX = maxAbs(a.rightX, b.rightX)
        rightY = maxAbs(a.rightY, b.rightY)
        val count = minOf(touches.size, a.touches.size, b.touches.size)
        for (i in 0 until count) {
            val src = if (a.touches[i].id >= 0) a.touches[i] else b.touches[i]
            touches[i].x = src.x
            touches[i].y = src.y
            touches[i].id = src.id
        }
        gyroX = a.gyroX
        gyroY = a.gyroY
        gyroZ = a.gyroZ
        accelX = a.accelX
        accelY = a.accelY
        accelZ = a.accelZ
        orientX = a.orientX
        orientY = a.orientY
        orientZ = a.orientZ
        orientW = a.orientW
    }

    infix fun or(o: ControllerState) = ControllerState(
        buttons = buttons or o.buttons,
        l2State = maxOf(l2State, o.l2State),
        r2State = maxOf(r2State, o.r2State),
        leftX = maxAbs(leftX, o.leftX),
        leftY = maxAbs(leftY, o.leftY),
        rightX = maxAbs(rightX, o.rightX),
        rightY = maxAbs(rightY, o.rightY),
        touches = touches.zip(o.touches) { a, b -> if (a.id >= 0) a else b }.toTypedArray(),
        gyroX = gyroX,
        gyroY = gyroY,
        gyroZ = gyroZ,
        accelX = accelX,
        accelY = accelY,
        accelZ = accelZ,
        orientX = orientX,
        orientY = orientY,
        orientZ = orientZ,
        orientW = orientW
    )

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (javaClass != other?.javaClass) return false
        other as ControllerState
        return buttons == other.buttons &&
            l2State == other.l2State &&
            r2State == other.r2State &&
            leftX == other.leftX &&
            leftY == other.leftY &&
            rightX == other.rightX &&
            rightY == other.rightY &&
            touchIdNext == other.touchIdNext &&
            touches.contentEquals(other.touches) &&
            gyroX == other.gyroX &&
            gyroY == other.gyroY &&
            gyroZ == other.gyroZ &&
            accelX == other.accelX &&
            accelY == other.accelY &&
            accelZ == other.accelZ &&
            orientX == other.orientX &&
            orientY == other.orientY &&
            orientZ == other.orientZ &&
            orientW == other.orientW
    }

    override fun hashCode(): Int {
        var result = buttons.hashCode()
        result = 31 * result + l2State.hashCode()
        result = 31 * result + r2State.hashCode()
        result = 31 * result + leftX
        result = 31 * result + leftY
        result = 31 * result + rightX
        result = 31 * result + rightY
        result = 31 * result + touchIdNext.hashCode()
        result = 31 * result + touches.contentHashCode()
        result = 31 * result + gyroX.hashCode()
        result = 31 * result + gyroY.hashCode()
        result = 31 * result + gyroZ.hashCode()
        result = 31 * result + accelX.hashCode()
        result = 31 * result + accelY.hashCode()
        result = 31 * result + accelZ.hashCode()
        result = 31 * result + orientX.hashCode()
        result = 31 * result + orientY.hashCode()
        result = 31 * result + orientZ.hashCode()
        result = 31 * result + orientW.hashCode()
        return result
    }

    fun startTouch(x: UShort, y: UShort): UByte? =
        touches
            .find { it.id < 0 }
            ?.also {
                it.id = touchIdNext.toByte()
                it.x = x
                it.y = y
                touchIdNext = ((touchIdNext + 1U) and 0x7fU).toUByte()
            }?.id?.toUByte()

    fun stopTouch(id: UByte) {
        touches.find { it.id >= 0 && it.id == id.toByte() }?.let { it.id = -1 }
    }

    fun setTouchPos(id: UByte, x: UShort, y: UShort): Boolean =
        touches.find { it.id >= 0 && it.id == id.toByte() }?.let {
            val r = it.x != x || it.y != y
            it.x = x
            it.y = y
            r
        } ?: false
}

class QuitReason(val value: Int) {
    override fun toString() = ChiakiNative.quitReasonToString(value)
    val isError = ChiakiNative.quitReasonIsError(value)
}

data class VideoStats(
    val fps: Double,
    val packetLoss: Double,
    val framesDecoded: Long,
    val isHardwareDecoder: Boolean,
    val decodeMs: Double = 0.0,
    val rttMs: Double = 0.0
)

sealed class Event
data object ConnectedEvent : Event()
data class LoginPinRequestEvent(val pinIncorrect: Boolean) : Event()
data class QuitEvent(val reason: QuitReason, val reasonString: String?) : Event()
data class RumbleEvent(val left16: Int, val right16: Int, val source: Int) : Event()
data class TriggerEffectsEvent(
    val typeLeft: Int,
    val leftBytes: ByteArray,
    val typeRight: Int,
    val rightBytes: ByteArray
) : Event()
data class HapticIntensityEvent(val intensityByte: Int) : Event()
data class TriggerIntensityEvent(val intensityByte: Int) : Event()
data class LedColorEvent(val r: Int, val g: Int, val b: Int) : Event()
data class PlayerIndexEvent(val index: Int) : Event()
data class KeyboardOpenedEvent(val text: String) : Event()
data class KeyboardTextChangedEvent(val text: String) : Event()
data object KeyboardClosedEvent : Event()
data object MotionResetEvent : Event()
data class VideoFecFailureEvent(val frameIndex: Int, val idrRequestSent: Boolean) : Event()
data class HapticsPcmEvent(val pcmBytes: ByteArray) : Event()

class CreateError(val errorCode: ErrorCode) : Exception("Failed to create a native object: $errorCode")

class Session(connectInfo: ConnectInfo, logFile: String?, logVerbose: Boolean) {
    private var nativePtr: Long
    var eventCallback: ((event: Event) -> Unit)? = null

    init {
        val result = ChiakiNative.CreateResult(0, 0)
        ChiakiNative.sessionCreate(result, connectInfo, logFile, logVerbose, this)
        val errorCode = ErrorCode(result.errorCode)
        if (!errorCode.isSuccess)
            throw CreateError(errorCode)
        nativePtr = result.ptr
    }

    fun start() = ErrorCode(ChiakiNative.sessionStart(nativePtr))
    fun stop() = ErrorCode(ChiakiNative.sessionStop(nativePtr))

    fun dispose() {
        if (nativePtr == 0L)
            return
        ChiakiNative.sessionJoin(nativePtr)
        ChiakiNative.sessionFree(nativePtr)
        nativePtr = 0L
    }

    private fun event(event: Event) {
        eventCallback?.invoke(event)
    }

    private fun eventConnected() = event(ConnectedEvent)
    private fun eventLoginPinRequest(pinIncorrect: Boolean) = event(LoginPinRequestEvent(pinIncorrect))
    private fun eventQuit(reasonValue: Int, reasonString: String?) = event(QuitEvent(QuitReason(reasonValue), reasonString))
    private fun eventRumble(left16: Int, right16: Int, source: Int) = event(RumbleEvent(left16, right16, source))
    private fun eventTriggerEffects(typeLeft: Int, leftBytes: ByteArray, typeRight: Int, rightBytes: ByteArray) =
        event(TriggerEffectsEvent(typeLeft, leftBytes, typeRight, rightBytes))
    private fun eventHapticIntensity(intensityByte: Int) = event(HapticIntensityEvent(intensityByte))
    private fun eventTriggerIntensity(intensityByte: Int) = event(TriggerIntensityEvent(intensityByte))
    private fun eventLedColor(r: Int, g: Int, b: Int) = event(LedColorEvent(r, g, b))
    private fun eventPlayerIndex(index: Int) = event(PlayerIndexEvent(index))
    private fun eventKeyboardOpened(text: String) = event(KeyboardOpenedEvent(text))
    private fun eventKeyboardTextChanged(text: String) = event(KeyboardTextChangedEvent(text))
    private fun eventKeyboardClosed() = event(KeyboardClosedEvent)
    private fun eventMotionReset() = event(MotionResetEvent)
    private fun eventVideoFecFailure(frameIndex: Int, idrRequestSent: Boolean) =
        event(VideoFecFailureEvent(frameIndex, idrRequestSent))
    private fun eventHapticsPcm(pcmBytes: ByteArray) = event(HapticsPcmEvent(pcmBytes))

    fun setSurface(surface: Surface?) {
        if (nativePtr != 0L) ChiakiNative.sessionSetSurface(nativePtr, surface)
    }

    fun setSoundMuted(muted: Boolean) {
        if (nativePtr != 0L) ChiakiNative.sessionSetSoundMuted(nativePtr, muted)
    }

    fun setUsbHapticsPcmEnabled(enabled: Boolean) {
        if (nativePtr != 0L) ChiakiNative.sessionSetUsbHapticsPcmEnabled(nativePtr, enabled)
    }

    fun connectMicrophone(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionConnectMicrophone(nativePtr) else 1)

    fun toggleMicrophone(muted: Boolean): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionToggleMicrophone(nativePtr, muted) else 1)

    fun sendMicPcm(pcm: ShortArray, count: Int) {
        if (nativePtr != 0L) ChiakiNative.sessionSendMicPcm(nativePtr, pcm, count)
    }

    fun keyboardSetText(text: String): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionKeyboardSetText(nativePtr, text) else 1)

    fun keyboardAccept(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionKeyboardAccept(nativePtr) else 1)

    fun keyboardReject(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionKeyboardReject(nativePtr) else 1)

    fun goHome(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionGoHome(nativePtr) else 1)

    fun gotoBed(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionGotoBed(nativePtr) else 1)

    fun requestIdr(): ErrorCode =
        ErrorCode(if (nativePtr != 0L) ChiakiNative.sessionRequestIdr(nativePtr) else 1)

    fun getVideoStats(): VideoStats {
        if (nativePtr == 0L) return VideoStats(0.0, 0.0, 0L, true, 0.0, 0.0)
        val arr = DoubleArray(6)
        ChiakiNative.sessionGetVideoStats(nativePtr, arr)
        return VideoStats(arr[0], arr[1], arr[2].toLong(), arr[3] >= 0.5, arr[4], arr[5])
    }

    fun setControllerState(controllerState: ControllerState) {
        if (nativePtr != 0L) ChiakiNative.sessionSetControllerState(nativePtr, controllerState)
    }

    fun setLoginPin(pin: String) {
        if (nativePtr != 0L) ChiakiNative.sessionSetLoginPin(nativePtr, pin)
    }
}

data class DiscoveryHost(
    val state: State,
    val hostRequestPort: UShort,
    val hostAddr: String?,
    val systemVersion: String?,
    val deviceDiscoveryProtocolVersion: String?,
    val hostName: String?,
    val hostType: String?,
    val hostId: String?,
    val runningAppTitleid: String?,
    val runningAppName: String?
) {
    enum class State {
        UNKNOWN,
        READY,
        STANDBY
    }

    val isPS5 get() = deviceDiscoveryProtocolVersion == "00030010"
}

data class DiscoveryServiceOptions(
    val hostsMax: ULong,
    val hostDropPings: ULong,
    val pingMs: ULong,
    val sendAddr: InetSocketAddress
)

class DiscoveryService(
    options: DiscoveryServiceOptions,
    val callback: ((hosts: List<DiscoveryHost>) -> Unit)?
) {
    companion object {
        fun wakeup(service: DiscoveryService?, host: String, userCredential: ULong, ps5: Boolean) =
            ErrorCode(ChiakiNative.discoveryServiceWakeup(service?.nativePtr ?: 0L, host, userCredential.toLong(), ps5))
    }

    private var nativePtr: Long

    init {
        val result = ChiakiNative.CreateResult(0, 0)
        ChiakiNative.discoveryServiceCreate(result, options, this)
        val errorCode = ErrorCode(result.errorCode)
        if (!errorCode.isSuccess)
            throw CreateError(errorCode)
        nativePtr = result.ptr
    }

    fun dispose() {
        if (nativePtr == 0L)
            return
        ChiakiNative.discoveryServiceFree(nativePtr)
        nativePtr = 0L
    }

    private fun hostsUpdated(hosts: Array<DiscoveryHost>) {
        val hostsList = hosts.toList()
        Log.i("Chiaki", "Discovered ${hostsList.size} hosts")
        callback?.invoke(hostsList)
    }
}

@Parcelize
data class RegistInfo(
    val target: Target,
    val host: String,
    val broadcast: Boolean,
    val psnOnlineId: String?,
    val psnAccountId: ByteArray?,
    val pin: Int
) : Parcelable {
    companion object {
        const val ACCOUNT_ID_SIZE = 8
    }
}

data class RegistHost(
    val target: Target,
    val apSsid: String,
    val apBssid: String,
    val apKey: String,
    val apName: String,
    val serverMac: ByteArray,
    val serverNickname: String,
    val rpRegistKey: ByteArray,
    val rpKeyType: UInt,
    val rpKey: ByteArray
)

sealed class RegistEvent
data object RegistEventCanceled : RegistEvent()
data object RegistEventFailed : RegistEvent()
class RegistEventSuccess(val host: RegistHost) : RegistEvent()

class Regist(
    info: RegistInfo,
    log: ChiakiLog,
    val callback: (RegistEvent) -> Unit
) {
    private var nativePtr: Long

    init {
        val result = ChiakiNative.CreateResult(0, 0)
        ChiakiNative.registStart(result, info, log, this)
        val errorCode = ErrorCode(result.errorCode)
        if (!errorCode.isSuccess)
            throw CreateError(errorCode)
        nativePtr = result.ptr
    }

    fun stop() {
        if (nativePtr != 0L) ChiakiNative.registStop(nativePtr)
    }

    fun dispose() {
        if (nativePtr == 0L)
            return
        ChiakiNative.registFree(nativePtr)
        nativePtr = 0L
    }

    private fun event(event: RegistEvent) {
        callback(event)
    }
}
