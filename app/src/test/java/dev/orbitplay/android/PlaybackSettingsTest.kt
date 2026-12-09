package dev.orbitplay.android

import dev.orbitplay.android.data.PlaybackSettings
import dev.orbitplay.android.data.ThemeMode
import dev.orbitplay.android.lib.VideoFPSPreset
import dev.orbitplay.android.lib.VideoResolutionPreset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PlaybackSettingsTest {
    @Test
    fun resolutionAndFpsPresetsMapAllSupportedValues() {
        val cases = listOf(
            360 to VideoResolutionPreset.RES_360P,
            540 to VideoResolutionPreset.RES_540P,
            720 to VideoResolutionPreset.RES_720P,
            1080 to VideoResolutionPreset.RES_1080P
        )
        for ((res, preset) in cases) {
            val s = PlaybackSettings(resolution = res, fps = 30, showHud = false)
            assertEquals(preset, s.resolutionPreset())
            assertEquals(VideoFPSPreset.FPS_30, s.fpsPreset())
            assertFalse(s.showHud)
        }

        val defaults = PlaybackSettings()
        assertEquals(720, defaults.resolution)
        assertEquals(60, defaults.fps)
        assertEquals(VideoResolutionPreset.RES_720P, defaults.resolutionPreset())
        assertEquals(VideoFPSPreset.FPS_60, defaults.fpsPreset())
        assertTrue(defaults.showHud)
        assertEquals(ThemeMode.SYSTEM, defaults.themeMode)
        assertEquals(ThemeMode.LIGHT, ThemeMode.fromId("light"))
        assertEquals(ThemeMode.DARK, ThemeMode.fromId("dark"))
    }
}
