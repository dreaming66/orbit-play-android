package dev.orbitplay.android.data

import dev.orbitplay.android.lib.Codec
import dev.orbitplay.android.lib.Target
import dev.orbitplay.android.lib.VideoFPSPreset
import dev.orbitplay.android.lib.VideoResolutionPreset

enum class PictureMode(val id: String) {
    FIT("fit"),
    FILL("fill"),
    STRETCH("stretch");

    companion object {
        fun fromId(id: String?): PictureMode = entries.firstOrNull { it.id == id } ?: FIT
    }
}

enum class RumbleStrength(val id: String, val scale: Float) {
    OFF("off", 0.0f),
    WEAK("weak", 0.5f),
    NORMAL("normal", 1.0f),
    STRONG("strong", 2.0f);

    companion object {
        fun fromId(id: String?): RumbleStrength = entries.firstOrNull { it.id == id } ?: NORMAL
    }
}

enum class FaceButtonLayout(val id: String) {
    AUTO("auto"),
    PLAYSTATION("playstation"),
    XBOX("xbox"),
    NINTENDO("nintendo");

    companion object {
        fun fromId(id: String?): FaceButtonLayout = entries.firstOrNull { it.id == id } ?: AUTO
    }
}

enum class StreamCodec(val id: String, val chiakiCodec: Codec) {
    H264("h264", Codec.CODEC_H264),
    HEVC("hevc", Codec.CODEC_H265),
    HEVC_HDR("hevc_hdr", Codec.CODEC_H265_HDR);

    companion object {
        fun fromId(id: String?): StreamCodec = entries.firstOrNull { it.id == id } ?: H264
    }
}

enum class ThemeMode(val id: String) {
    SYSTEM("system"),
    LIGHT("light"),
    DARK("dark");

    companion object {
        fun fromId(id: String?): ThemeMode = entries.firstOrNull { it.id == id } ?: SYSTEM
    }
}

data class PlaybackSettings(
    val resolution: Int = 720,
    val fps: Int = 60,
    val bitrateKbps: Int = 10000,
    val codec: StreamCodec = StreamCodec.H264,
    val hardwareDecoding: Boolean = true,
    val pictureMode: PictureMode = PictureMode.FIT,
    val soundEnabled: Boolean = true,
    val keyboardEnabled: Boolean = true,
    val reconnectEnabled: Boolean = true,
    val powerOffOnStop: Boolean = false,
    val rumbleStrength: RumbleStrength = RumbleStrength.NORMAL,
    val triggersEnabled: Boolean = true,
    val hapticsEnabled: Boolean = true,
    val disableAudio: Boolean = false,
    val disableVideo: Boolean = false,
    val enableIdrOnFecFailure: Boolean = true,
    val packetLossMax: Double = 0.05,
    val showHud: Boolean = true,
    val themeMode: ThemeMode = ThemeMode.SYSTEM,
    val onScreenControls: Boolean = false,
    val touchpadOnly: Boolean = false,
    val motionEnabled: Boolean = true,
    val faceButtonLayout: FaceButtonLayout = FaceButtonLayout.AUTO,
    val padMapping: Map<String, String> = defaultPadMapping()
) {
    fun resolutionPreset(): VideoResolutionPreset = when (resolution) {
        360 -> VideoResolutionPreset.RES_360P
        540 -> VideoResolutionPreset.RES_540P
        1080 -> VideoResolutionPreset.RES_1080P
        else -> VideoResolutionPreset.RES_720P
    }

    fun fpsPreset(): VideoFPSPreset = when (fps) {
        30 -> VideoFPSPreset.FPS_30
        else -> VideoFPSPreset.FPS_60
    }

    companion object {
        val PAD_BUTTON_ORDER = listOf(
            "south" to "Bottom face button",
            "east" to "Right face button",
            "west" to "Left face button",
            "north" to "Top face button",
            "dpad_up" to "D-pad up",
            "dpad_down" to "D-pad down",
            "dpad_left" to "D-pad left",
            "dpad_right" to "D-pad right",
            "left_shoulder" to "Left shoulder button",
            "right_shoulder" to "Right shoulder button",
            "left_trigger" to "Left trigger",
            "right_trigger" to "Right trigger",
            "left_stick" to "Left stick click",
            "right_stick" to "Right stick click",
            "start" to "Start button (Options, Menu, +)",
            "back" to "Back button (Create, View, −)",
            "guide" to "Home button (PS, Xbox, Home)",
            "touchpad" to "Touchpad click",
            "misc1" to "Extra button (mute, Share, Capture)"
        )

        val PAD_ACTIONS = listOf(
            "cross", "circle", "square", "triangle",
            "up", "down", "left", "right",
            "l1", "r1", "l2", "r2", "l3", "r3",
            "options", "create", "ps", "touchpad", "mic", ""
        )

        fun defaultPadMapping(): Map<String, String> = linkedMapOf(
            "south" to "cross",
            "east" to "circle",
            "west" to "square",
            "north" to "triangle",
            "dpad_up" to "up",
            "dpad_down" to "down",
            "dpad_left" to "left",
            "dpad_right" to "right",
            "left_shoulder" to "l1",
            "right_shoulder" to "r1",
            "left_trigger" to "l2",
            "right_trigger" to "r2",
            "left_stick" to "l3",
            "right_stick" to "r3",
            "start" to "options",
            "back" to "create",
            "guide" to "ps",
            "touchpad" to "touchpad",
            "misc1" to "mic"
        )
    }
}

data class SavedRegistration(
    val targetValue: Int = Target.PS5_1.value,
    val host: String,
    val nickname: String,
    val registKeyBase64: String,
    val morningHex: String,
    val serverMacHex: String = "",
    val rpKeyHex: String = ""
) {
    val isPs5: Boolean get() = Target.fromValue(targetValue).isPS5
}

data class SavedConsole(
    val host: String,
    val name: String = "",
    val token: String = "",
    val identity: String = "",
    val game: String = "",
    val macHex: String = "",
    val isManualChiaki: Boolean = false
)

data class SavedLink(
    val host: String,
    val key: String,
    val token: String
)

data class InstalledGame(
    val id: String,
    val name: String,
    val platform: String
)

data class ConsoleRow(
    val host: String,
    val name: String,
    val consoleName: String,
    val selected: Boolean,
    val paired: Boolean,
    val away: Boolean,
    val macHex: String = "",
    val isManualChiaki: Boolean = false
)

data class PreparationPreview(
    val kind: String,
    val proof: String,
    val identity: String,
    val newIdentity: Boolean,
    val recovering: Boolean
)

data class LinkStatusInfo(
    val available: Boolean = false,
    val configured: Boolean = false,
    val route: String? = null,
    val elsewhere: Boolean = false,
    val online: Boolean = false,
    val path: String? = null,
    val rttMs: Int? = null
)
