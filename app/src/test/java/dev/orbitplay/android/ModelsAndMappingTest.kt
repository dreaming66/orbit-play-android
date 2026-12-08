package dev.orbitplay.android

import dev.orbitplay.android.data.*
import dev.orbitplay.android.lib.Codec
import dev.orbitplay.android.lib.ConnectInfo
import dev.orbitplay.android.lib.ConnectVideoProfile
import dev.orbitplay.android.lib.ControllerState
import dev.orbitplay.android.lib.Target
import dev.orbitplay.android.lib.VideoFPSPreset
import dev.orbitplay.android.lib.VideoResolutionPreset
import org.junit.Assert.*
import org.junit.Test

class ModelsAndMappingTest {
    @Test
    fun playbackPresetsAndPadMappingAreValid() {
        val defaults = PlaybackSettings()
        assertEquals(VideoResolutionPreset.RES_720P, defaults.resolutionPreset())
        assertEquals(VideoFPSPreset.FPS_60, defaults.fpsPreset())
        assertTrue(defaults.enableIdrOnFecFailure)
        assertEquals(0.05, defaults.packetLossMax, 1e-6)
        assertEquals(19, defaults.padMapping.size)
        assertEquals("cross", defaults.padMapping["south"])
        assertEquals("circle", defaults.padMapping["east"])
        assertEquals("mic", defaults.padMapping["misc1"])
        assertEquals(1.0f, RumbleStrength.NORMAL.scale, 1e-5f)
        assertEquals(2.0f, RumbleStrength.STRONG.scale, 1e-5f)
    }

    @Test
    fun controllerStateMergeAndTouchLifecycleWork() {
        val hw = ControllerState(
            buttons = ControllerState.BUTTON_CROSS,
            l2State = 200U,
            leftX = 12000
        )
        val touch = ControllerState(
            buttons = ControllerState.BUTTON_PS,
            r2State = 255U,
            rightY = -15000
        )
        val tid = touch.startTouch(500U, 300U)
        assertNotNull(tid)
        assertTrue(touch.setTouchPos(tid!!, 900U, 400U))

        val merged = hw or touch
        assertEquals(ControllerState.BUTTON_CROSS or ControllerState.BUTTON_PS, merged.buttons)
        assertEquals(200.toUByte(), merged.l2State)
        assertEquals(255.toUByte(), merged.r2State)
        assertEquals(12000.toShort(), merged.leftX)
        assertEquals((-15000).toShort(), merged.rightY)
        assertEquals(900.toUShort(), merged.touches[0].x)

        touch.stopTouch(tid)
        assertEquals((-1).toByte(), touch.touches[0].id)
    }

    @Test
    fun savedRegistrationIdentifiesPs5AndPs4() {
        val ps5 = SavedRegistration(
            targetValue = Target.PS5_1.value,
            host = "192.168.1.50",
            nickname = "PS5",
            registKeyBase64 = "AAAA",
            morningHex = "00"
        )
        val ps4 = ps5.copy(targetValue = Target.PS4_10.value)
        assertTrue(ps5.isPs5)
        assertFalse(ps4.isPs5)
    }

    @Test
    fun connectInfoSupportsMtuAndReorderOverrides() {
        val profile = ConnectVideoProfile(1280, 720, 60, 10000, Codec.CODEC_H265)
        val lanInfo = ConnectInfo(
            ps5 = true,
            host = "192.168.1.50",
            registKey = ByteArray(16),
            morning = ByteArray(16),
            videoProfile = profile
        )
        assertEquals(0, lanInfo.mtuMax)
        assertEquals(0, lanInfo.avReorderTimeoutUs)

        val linkInfo = lanInfo.copy(
            host = "127.0.0.1",
            mtuMax = 1180,
            avReorderTimeoutUs = 36000
        )
        assertEquals("127.0.0.1", linkInfo.host)
        assertEquals(1180, linkInfo.mtuMax)
        assertEquals(36000, linkInfo.avReorderTimeoutUs)
    }
}
