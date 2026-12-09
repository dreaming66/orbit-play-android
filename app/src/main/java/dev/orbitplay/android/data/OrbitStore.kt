package dev.orbitplay.android.data

import android.content.Context
import dev.orbitplay.android.lib.Target
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

class OrbitStore(context: Context) {
    val dir: File = File(context.filesDir, "orbit-play").apply { mkdirs() }
    val linkDir: File = File(dir, "link").apply { mkdirs() }
    val logDir: File = File(dir, "logs").apply { mkdirs() }
    private val stateFile = File(dir, "console.json")
    private val eventsFile = File(dir, "events.log")
    private val olderEventsFile = File(dir, "events.log.1")
    private val saveLock = Any()
    private val eventsLock = Any()

    companion object {
        private const val EVENTS_LIMIT = 48 * 1024L
    }

    fun loadRaw(): JSONObject {
        synchronized(saveLock) {
            if (!stateFile.exists()) return JSONObject()
            return try {
                JSONObject(stateFile.readText(Charsets.UTF_8))
            } catch (_: Exception) {
                JSONObject()
            }
        }
    }

    fun saveRaw(obj: JSONObject) {
        synchronized(saveLock) {
            val tmp = File(dir, ".console-${System.nanoTime()}.tmp")
            tmp.writeText(obj.toString(2), Charsets.UTF_8)
            if (!tmp.renameTo(stateFile)) {
                stateFile.writeText(obj.toString(2), Charsets.UTF_8)
                tmp.delete()
            }
        }
    }

    fun appendEvent(event: JSONObject) {
        synchronized(eventsLock) {
            try {
                if (eventsFile.exists() && eventsFile.length() > EVENTS_LIMIT) {
                    if (olderEventsFile.exists()) olderEventsFile.delete()
                    eventsFile.renameTo(olderEventsFile)
                }
                eventsFile.appendText(event.toString() + "\n", Charsets.UTF_8)
            } catch (_: Exception) {
            }
        }
    }

    fun loadEvents(): List<JSONObject> {
        synchronized(eventsLock) {
            val out = mutableListOf<JSONObject>()
            for (file in listOf(olderEventsFile, eventsFile)) {
                if (!file.exists()) continue
                try {
                    file.forEachLine(Charsets.UTF_8) { line ->
                        val trimmed = line.trim()
                        if (trimmed.startsWith("{")) {
                            try {
                                out.add(JSONObject(trimmed))
                            } catch (_: Exception) {
                            }
                        }
                    }
                } catch (_: Exception) {
                }
            }
            return out
        }
    }

    fun loadSettings(root: JSONObject): PlaybackSettings {
        val obj = root.optJSONObject("settings") ?: return PlaybackSettings()
        val padObj = obj.optJSONObject("pad")
        val padMap = PlaybackSettings.defaultPadMapping().toMutableMap()
        if (padObj != null) {
            for (button in padMap.keys.toList()) {
                val action = padObj.optString(button, padMap[button] ?: "")
                if (action in PlaybackSettings.PAD_ACTIONS) {
                    padMap[button] = action
                }
            }
        }
        return PlaybackSettings(
            resolution = obj.optInt("resolution", 720).let { if (it in listOf(360, 540, 720, 1080)) it else 720 },
            fps = obj.optInt("fps", 60).let { if (it in listOf(30, 60)) it else 60 },
            bitrateKbps = obj.optInt("bitrate", 10000).coerceIn(1000, 50000),
            codec = StreamCodec.fromId(obj.optString("codec", "h264")),
            hardwareDecoding = obj.optBoolean("hardware_decoding", true),
            pictureMode = PictureMode.fromId(obj.optString("picture", "fit")),
            soundEnabled = obj.optBoolean("sound", true),
            keyboardEnabled = obj.optBoolean("keyboard", true),
            reconnectEnabled = obj.optBoolean("reconnect", true),
            powerOffOnStop = obj.optBoolean("power_off", false),
            rumbleStrength = RumbleStrength.fromId(obj.optString("rumble", "normal")),
            triggersEnabled = obj.optBoolean("triggers", true),
            hapticsEnabled = obj.optBoolean("haptics", true),
            disableAudio = obj.optBoolean("disable_audio", false),
            disableVideo = obj.optBoolean("disable_video", false),
            enableIdrOnFecFailure = obj.optBoolean("idr_on_fec_failure", true),
            packetLossMax = obj.optDouble("packet_loss_max", 0.05).coerceIn(0.01, 1.0),
            showHud = obj.optBoolean("show_hud", true),
            themeMode = ThemeMode.fromId(obj.optString("theme", "system")),
            onScreenControls = obj.optBoolean("on_screen_controls", false),
            touchpadOnly = obj.optBoolean("touchpad_only", false),
            motionEnabled = obj.optBoolean("motion_enabled", true),
            faceButtonLayout = FaceButtonLayout.fromId(obj.optString("face_button_layout", "auto")),
            padMapping = padMap
        )
    }

    fun settingsToJson(s: PlaybackSettings): JSONObject {
        val padObj = JSONObject()
        s.padMapping.forEach { (k, v) -> padObj.put(k, v) }
        return JSONObject()
            .put("resolution", s.resolution)
            .put("fps", s.fps)
            .put("bitrate", s.bitrateKbps)
            .put("codec", s.codec.id)
            .put("hardware_decoding", s.hardwareDecoding)
            .put("picture", s.pictureMode.id)
            .put("sound", s.soundEnabled)
            .put("keyboard", s.keyboardEnabled)
            .put("reconnect", s.reconnectEnabled)
            .put("power_off", s.powerOffOnStop)
            .put("rumble", s.rumbleStrength.id)
            .put("triggers", s.triggersEnabled)
            .put("haptics", s.hapticsEnabled)
            .put("disable_audio", s.disableAudio)
            .put("disable_video", s.disableVideo)
            .put("idr_on_fec_failure", s.enableIdrOnFecFailure)
            .put("packet_loss_max", s.packetLossMax)
            .put("show_hud", s.showHud)
            .put("theme", s.themeMode.id)
            .put("on_screen_controls", s.onScreenControls)
            .put("touchpad_only", s.touchpadOnly)
            .put("motion_enabled", s.motionEnabled)
            .put("face_button_layout", s.faceButtonLayout.id)
            .put("pad", padObj)
    }

    fun regToJson(reg: SavedRegistration): JSONObject = JSONObject()
        .put("target", reg.targetValue)
        .put("host", reg.host)
        .put("nickname", reg.nickname)
        .put("regist_key", reg.registKeyBase64)
        .put("morning", reg.morningHex)
        .put("server_mac", reg.serverMacHex)
        .put("rp_key", reg.rpKeyHex)

    fun regFromJson(obj: JSONObject?): SavedRegistration? {
        obj ?: return null
        val host = obj.optString("host", "")
        val registKey = obj.optString("regist_key", "")
        val morning = obj.optString("morning", "")
        if (host.isEmpty() || registKey.isEmpty() || morning.length != 32) return null
        return SavedRegistration(
            targetValue = obj.optInt("target", Target.PS5_1.value),
            host = host,
            nickname = obj.optString("nickname", "PlayStation"),
            registKeyBase64 = registKey,
            morningHex = morning,
            serverMacHex = obj.optString("server_mac", ""),
            rpKeyHex = obj.optString("rp_key", "")
        )
    }

    fun listChiakiLogFiles(): List<File> {
        return (logDir.listFiles()?.filter { it.isFile && it.name.endsWith(".log") } ?: emptyList())
            .sortedByDescending { it.lastModified() }
    }

    fun createChiakiLogFile(): File {
        val name = "session-${System.currentTimeMillis()}.log"
        val files = listChiakiLogFiles()
        if (files.size >= 15) {
            files.drop(14).forEach { it.delete() }
        }
        return File(logDir, name)
    }
}
