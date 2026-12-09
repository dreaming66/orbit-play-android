package dev.orbitplay.android.input

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.*
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Build
import android.util.Log
import dev.orbitplay.android.data.RumbleStrength
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.Executors
import kotlin.math.roundToInt

/**
 * Manages USB-OTG DualSense / DualSense Edge devices:
 * - Adaptive trigger effects (bytes 11..32 of USB HID Output Report 0x02)
 * - Lightbar RGB + Player indicator LEDs + Mic mute LED
 * - Dual-motor rumble & trigger/haptic intensity scaling
 * - 4-channel USB DualSense haptic audio routing when audio endpoint is present
 */
class DualSenseUsbManager(private val context: Context) {
    companion object {
        private const val TAG = "DualSenseUsb"
        private const val ACTION_USB_PERMISSION = "dev.orbitplay.android.USB_PERMISSION"
        const val SONY_VENDOR_ID = 0x054C
        const val DUALSENSE_PRODUCT_ID = 0x0CE6
        const val DUALSENSE_EDGE_PRODUCT_ID = 0x0DF2
    }

    private val usbManager = context.getSystemService(Context.USB_SERVICE) as UsbManager
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    private val lock = Any()
    private var connection: UsbDeviceConnection? = null
    private var usbInterface: UsbInterface? = null
    private var outEndpoint: UsbEndpoint? = null
    private var connectedDevice: UsbDevice? = null

    private var hapticsAudioTrack: AudioTrack? = null
    private var hapticsDevice: AudioDeviceInfo? = null

    private val _usbConnected = MutableStateFlow(false)
    val usbConnected: StateFlow<Boolean> = _usbConnected.asStateFlow()

    val hasUsbHapticsAudio: Boolean get() = synchronized(lock) { hapticsDevice != null }

    // Cached DualSense output report state
    private var rumbleLeft = 0
    private var rumbleRight = 0
    private var triggerLeftType = 0
    private var triggerLeftData = ByteArray(10)
    private var triggerRightType = 0
    private var triggerRightData = ByteArray(10)
    private var hapticIntensity = 0x00
    private var triggerIntensity = 0x00
    private var ledR = 0
    private var ledG = 64
    private var ledB = 255
    private var playerIndex = 0
    private var micMutedLed = false
    private val usbIoExecutor = Executors.newSingleThreadExecutor()
    private val txReportBuf = ByteArray(48)
    @Volatile
    private var reportPending = false

    private var registered = false
    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context?, intent: Intent?) {
            when (intent?.action) {
                ACTION_USB_PERMISSION,
                UsbManager.ACTION_USB_DEVICE_ATTACHED -> scanAndAttach()
                UsbManager.ACTION_USB_DEVICE_DETACHED -> {
                    val dev = if (Build.VERSION.SDK_INT >= 33) {
                        intent.getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
                    } else {
                        @Suppress("DEPRECATION")
                        intent.getParcelableExtra(UsbManager.EXTRA_DEVICE)
                    }
                    if (dev != null && dev.deviceId == connectedDevice?.deviceId) {
                        detachUsb()
                    }
                }
            }
        }
    }

    fun start() {
        if (!registered) {
            val filter = IntentFilter().apply {
                addAction(ACTION_USB_PERMISSION)
                addAction(UsbManager.ACTION_USB_DEVICE_ATTACHED)
                addAction(UsbManager.ACTION_USB_DEVICE_DETACHED)
            }
            if (Build.VERSION.SDK_INT >= 33) {
                context.registerReceiver(usbReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                @Suppress("UnspecifiedRegisterReceiverFlag")
                context.registerReceiver(usbReceiver, filter)
            }
            registered = true
        }
        scanAndAttach()
    }

    fun stop() {
        if (registered) {
            try {
                context.unregisterReceiver(usbReceiver)
            } catch (_: Exception) {
            }
            registered = false
        }
        detachUsb()
    }

    fun scanAndAttach() {
        val candidate = usbManager.deviceList.values.firstOrNull { isDualSense(it) }
        if (candidate == null) {
            detachUsb()
            return
        }
        if (connectedDevice?.deviceId == candidate.deviceId && connection != null) {
            refreshHapticsAudioDevice()
            return
        }
        if (!usbManager.hasPermission(candidate)) {
            val flags = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            val pi = PendingIntent.getBroadcast(context, 0, Intent(ACTION_USB_PERMISSION), flags)
            try {
                usbManager.requestPermission(candidate, pi)
            } catch (_: Exception) {
            }
            return
        }
        openDevice(candidate)
    }

    private fun isDualSense(dev: UsbDevice): Boolean =
        dev.vendorId == SONY_VENDOR_ID &&
            (dev.productId == DUALSENSE_PRODUCT_ID || dev.productId == DUALSENSE_EDGE_PRODUCT_ID)

    private fun openDevice(dev: UsbDevice) {
        detachUsb()
        for (i in 0 until dev.interfaceCount) {
            val intf = dev.getInterface(i)
            if (intf.interfaceClass != UsbConstants.USB_CLASS_HID) continue
            var epOut: UsbEndpoint? = null
            for (j in 0 until intf.endpointCount) {
                val ep = intf.getEndpoint(j)
                if (ep.direction == UsbConstants.USB_DIR_OUT &&
                    ep.type == UsbConstants.USB_ENDPOINT_XFER_INT
                ) {
                    epOut = ep
                    break
                }
            }
            if (epOut == null) continue
            val conn = usbManager.openDevice(dev) ?: return
            if (!conn.claimInterface(intf, true)) {
                conn.close()
                return
            }
            synchronized(lock) {
                connection = conn
                usbInterface = intf
                outEndpoint = epOut
                connectedDevice = dev
            }
            refreshHapticsAudioDevice()
            _usbConnected.value = true
            sendOutputReport()
            Log.i(TAG, "Opened USB DualSense ${dev.productName}")
            return
        }
    }

    private fun refreshHapticsAudioDevice() {
        val outputs = audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
        val usbOut = outputs.firstOrNull { dev ->
            dev.type == AudioDeviceInfo.TYPE_USB_DEVICE &&
                (dev.productName?.toString()?.contains("Wireless Controller", ignoreCase = true) == true ||
                    dev.productName?.toString()?.contains("DualSense", ignoreCase = true) == true)
        }
        synchronized(lock) {
            if (usbOut == null) {
                hapticsDevice = null
                hapticsAudioTrack?.release()
                hapticsAudioTrack = null
            } else {
                hapticsDevice = usbOut
            }
        }
    }

    fun detachClearEffects() {
        synchronized(lock) {
            rumbleLeft = 0
            rumbleRight = 0
            triggerLeftType = 0x05
            triggerRightType = 0x05
            triggerLeftData = ByteArray(10)
            triggerRightData = ByteArray(10)
        }
        sendOutputReport()
    }

    private fun detachUsb() {
        synchronized(lock) {
            try {
                usbInterface?.let { intf -> connection?.releaseInterface(intf) }
                connection?.close()
            } catch (_: Exception) {
            }
            connection = null
            usbInterface = null
            outEndpoint = null
            connectedDevice = null
            hapticsDevice = null
            hapticsAudioTrack?.release()
            hapticsAudioTrack = null
        }
        _usbConnected.value = false
    }

    fun setRumble(left16: Int, right16: Int, strength: RumbleStrength, source: Int, hapticsEnabled: Boolean) {
        if (source != 0 && !hapticsEnabled) return
        val left8 = ((left16 ushr 8).toFloat() * strength.scale).roundToInt().coerceIn(0, 255)
        val right8 = ((right16 ushr 8).toFloat() * strength.scale).roundToInt().coerceIn(0, 255)
        synchronized(lock) {
            rumbleLeft = left8
            rumbleRight = right8
        }
        sendOutputReport()
    }

    fun setTriggerEffects(
        typeLeft: Int,
        leftBytes: ByteArray,
        typeRight: Int,
        rightBytes: ByteArray,
        enabled: Boolean
    ) {
        synchronized(lock) {
            if (!enabled) {
                triggerLeftType = 0
                triggerRightType = 0
                triggerLeftData.fill(0)
                triggerRightData.fill(0)
            } else {
                triggerLeftType = typeLeft and 0xFF
                triggerRightType = typeRight and 0xFF
                triggerLeftData.fill(0)
                triggerRightData.fill(0)
                System.arraycopy(leftBytes, 0, triggerLeftData, 0, minOf(leftBytes.size, 10))
                System.arraycopy(rightBytes, 0, triggerRightData, 0, minOf(rightBytes.size, 10))
            }
        }
        sendOutputReport()
    }

    fun setHapticIntensity(intensityByte: Int) {
        synchronized(lock) { hapticIntensity = intensityByte and 0xFF }
        sendOutputReport()
    }

    fun setTriggerIntensity(intensityByte: Int) {
        synchronized(lock) { triggerIntensity = intensityByte and 0xFF }
        sendOutputReport()
    }

    fun setLedColor(r: Int, g: Int, b: Int) {
        synchronized(lock) {
            ledR = r and 0xFF
            ledG = g and 0xFF
            ledB = b and 0xFF
        }
        sendOutputReport()
    }

    fun setPlayerIndex(index: Int) {
        synchronized(lock) { playerIndex = index.coerceIn(0, 4) }
        sendOutputReport()
    }

    fun setMicMutedLed(muted: Boolean) {
        synchronized(lock) { micMutedLed = muted }
        sendOutputReport()
    }

    fun writeHapticsPcm(pcmBytes: ByteArray) {
        val dev = synchronized(lock) { hapticsDevice } ?: return
        var track = synchronized(lock) { hapticsAudioTrack }
        if (track == null) {
            try {
                val minBuf = AudioTrack.getMinBufferSize(
                    48000,
                    AudioFormat.CHANNEL_OUT_QUAD,
                    AudioFormat.ENCODING_PCM_16BIT
                ).coerceAtLeast(480 * 4 * 4)
                track = AudioTrack.Builder()
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_GAME)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build()
                    )
                    .setAudioFormat(
                        AudioFormat.Builder()
                            .setSampleRate(48000)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_QUAD)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .build()
                    )
                    .setBufferSizeInBytes(minBuf)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build()
                track.preferredDevice = dev
                track.play()
                synchronized(lock) { hapticsAudioTrack = track }
            } catch (e: Exception) {
                Log.w(TAG, "Failed to open DualSense USB haptics AudioTrack", e)
                return
            }
        }
        try {
            track.write(pcmBytes, 0, pcmBytes.size, AudioTrack.WRITE_NON_BLOCKING)
        } catch (_: Exception) {
        }
    }

    private fun playerLedMask(index: Int): Byte = when (index) {
        1 -> 0x04
        2 -> 0x0A
        3 -> 0x15
        4 -> 0x1B
        else -> 0x00
    }.toByte()

    private fun sendOutputReport() {
        synchronized(lock) {
            if (connection == null) return
            if (reportPending) return
            reportPending = true
        }
        usbIoExecutor.execute {
            val conn: UsbDeviceConnection
            val ep: UsbEndpoint?
            val intfId: Int
            synchronized(lock) {
                reportPending = false
                conn = connection ?: return@execute
                ep = outEndpoint
                intfId = usbInterface?.id ?: 0
                val buf = txReportBuf
                buf.fill(0)
                buf[0] = 0x02 // DualSense USB output report ID
                buf[1] = 0xFF.toByte() // valid_flag0: motor rumble + R2/L2 triggers + mic mute
                buf[2] = 0xF7.toByte() // valid_flag1: lightbar + player LEDs + motor power reduction (0x40)
                buf[3] = rumbleRight.toByte()
                buf[4] = rumbleLeft.toByte()
                buf[9] = if (micMutedLed) 0x01 else 0x00
                buf[10] = if (micMutedLed) 0x10 else 0x00
                buf[11] = triggerRightType.toByte()
                System.arraycopy(triggerRightData, 0, buf, 12, 10)
                buf[22] = triggerLeftType.toByte()
                System.arraycopy(triggerLeftData, 0, buf, 23, 10)
                buf[37] = ((triggerIntensity and 0xF0) or (hapticIntensity and 0x0F)).toByte()
                buf[42] = 0x02
                buf[43] = 0x00
                buf[44] = playerLedMask(playerIndex)
                buf[45] = ledR.toByte()
                buf[46] = ledG.toByte()
                buf[47] = ledB.toByte()
                try {
                    val sent = if (ep != null) conn.bulkTransfer(ep, buf, buf.size, 40) else -1
                    if (sent <= 0) {
                        conn.controlTransfer(0x21, 0x09, 0x0202, intfId, buf, buf.size, 40)
                    }
                } catch (_: Exception) {
                }
            }
        }
    }
}
