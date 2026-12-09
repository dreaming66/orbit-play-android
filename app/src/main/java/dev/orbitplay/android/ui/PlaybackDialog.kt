package dev.orbitplay.android.ui

import android.content.Context
import android.content.res.ColorStateList
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.SeekBar
import dev.orbitplay.android.data.PictureMode
import dev.orbitplay.android.data.StreamCodec
import dev.orbitplay.android.i18n.OrbitI18n.tr
import dev.orbitplay.android.service.OrbitService

object PlaybackDialog {
    fun show(context: Context, service: OrbitService) {
        var s = service.uiState.value.settings
        val box = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }

        fun save() {
            service.updateSettings(s)
        }

        // ---- Video Card ----
        box.addView(UiHelper.sectionLabel(context, tr("Video")))
        val videoCard = UiHelper.cardContainer(context)

        val resolutions = listOf(360, 540, 720, 1080)
        val curRes = if (s.resolution in resolutions) s.resolution else 720
        videoCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Resolution"),
                resolutions,
                curRes,
                labelOf = { "${it}p" }
            ) { v ->
                s = s.copy(resolution = v)
                save()
            }
        )

        val fpsOptions = listOf(30, 60)
        val curFps = if (s.fps in fpsOptions) s.fps else 60
        videoCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Frame rate"),
                fpsOptions,
                curFps,
                labelOf = { "$it fps" }
            ) { v ->
                s = s.copy(fps = v)
                save()
            }
        )

        val codecs = listOf(StreamCodec.H264, StreamCodec.HEVC, StreamCodec.HEVC_HDR)
        videoCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Video codec"),
                codecs,
                s.codec,
                labelOf = {
                    when (it) {
                        StreamCodec.H264 -> tr("H.264")
                        StreamCodec.HEVC -> "HEVC"
                        StreamCodec.HEVC_HDR -> "HEVC HDR"
                    }
                }
            ) { v ->
                s = s.copy(codec = v)
                save()
            }
        )

        val pictureModes = PictureMode.entries.toList()
        videoCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Picture size"),
                pictureModes,
                s.pictureMode,
                labelOf = {
                    when (it) {
                        PictureMode.FIT -> tr("Fit")
                        PictureMode.FILL -> tr("Fill")
                        PictureMode.STRETCH -> tr("Stretch")
                    }
                }
            ) { v ->
                s = s.copy(pictureMode = v)
                save()
            }
        )

        val bitrateHeader = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, UiHelper.dp(context, 8), 0, UiHelper.dp(context, 4))
        }
        val bitrateMbps = (s.bitrateKbps / 1000).coerceIn(1, 50)
        val bitrateTitle = UiHelper.bodyText(context, tr("Bitrate"), muted = false, sizeSp = 13.5f).apply {
            typeface = UiHelper.mediumFont()
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val bitratePill = UiHelper.pillBadge(context, "$bitrateMbps Mbps", fgColor = UiHelper.YELLOW)
        bitrateHeader.addView(bitrateTitle)
        bitrateHeader.addView(bitratePill)
        videoCard.addView(bitrateHeader)

        val seek = SeekBar(context).apply {
            max = 49
            progress = bitrateMbps - 1
            progressTintList = ColorStateList.valueOf(UiHelper.ACCENT)
            thumbTintList = ColorStateList.valueOf(UiHelper.YELLOW)
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, p: Int, fromUser: Boolean) {
                    val mbps = p + 1
                    bitratePill.text = "$mbps Mbps"
                    if (fromUser) {
                        s = s.copy(bitrateKbps = mbps * 1000)
                        save()
                    }
                }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            })
        }
        videoCard.addView(seek)

        val (hwRow, _) = UiHelper.switchRow(
            context,
            tr("Hardware video decoding"),
            tr("Use MediaCodec hardware acceleration when available"),
            s.hardwareDecoding
        ) { c -> s = s.copy(hardwareDecoding = c); save() }
        videoCard.addView(hwRow)

        videoCard.addView(
            UiHelper.bodyText(
                context,
                tr("Stream profile applies on next connection"),
                muted = true,
                sizeSp = 11.5f
            ).apply { setPadding(0, UiHelper.dp(context, 4), 0, 0) }
        )
        box.addView(videoCard)

        // ---- Audio, Touch & HUD Card ----
        box.addView(UiHelper.sectionLabel(context, tr("Audio & Touch")))
        val touchCard = UiHelper.cardContainer(context)

        val (hudRow, _) = UiHelper.switchRow(
            context,
            tr("Show FPS, latency & packet loss HUD"),
            tr("Display translucent FPS, latency and packet loss in the top-left corner"),
            s.showHud
        ) { c -> s = s.copy(showHud = c); save() }
        touchCard.addView(hudRow)

        val (sndRow, _) = UiHelper.switchRow(
            context,
            tr("Sound"),
            null,
            s.soundEnabled
        ) { c -> s = s.copy(soundEnabled = c); save() }
        touchCard.addView(sndRow)

        val (oscRow, _) = UiHelper.switchRow(
            context,
            tr("On-screen virtual controls"),
            tr("Show touch buttons and sticks when no controller is attached"),
            s.onScreenControls
        ) { c -> s = s.copy(onScreenControls = c); save() }
        touchCard.addView(oscRow)

        val (tpRow, _) = UiHelper.switchRow(
            context,
            tr("Touchpad-only overlay"),
            tr("Map screen area to PS5 touchpad gestures"),
            s.touchpadOnly
        ) { c -> s = s.copy(touchpadOnly = c); save() }
        touchCard.addView(tpRow)

        val (kbRow, _) = UiHelper.switchRow(
            context,
            tr("Console keyboard input"),
            tr("Open text dialog when console opens on-screen keyboard"),
            s.keyboardEnabled
        ) { c -> s = s.copy(keyboardEnabled = c); save() }
        touchCard.addView(kbRow)
        box.addView(touchCard)

        // ---- Session & Reliability Card ----
        box.addView(UiHelper.sectionLabel(context, tr("Session & Reliability")))
        val relCard = UiHelper.cardContainer(context)

        val (recRow, _) = UiHelper.switchRow(
            context,
            tr("Reconnect automatically"),
            null,
            s.reconnectEnabled
        ) { c -> s = s.copy(reconnectEnabled = c); save() }
        relCard.addView(recRow)

        val (idrRow, _) = UiHelper.switchRow(
            context,
            tr("Request IDR on FEC failure"),
            tr("Chiaki-ng fast keyframe recovery after packet bursts"),
            s.enableIdrOnFecFailure
        ) { c -> s = s.copy(enableIdrOnFecFailure = c); save() }
        relCard.addView(idrRow)

        val lossThresholds = listOf(0.01, 0.05, 0.10, 0.25)
        val curLoss = lossThresholds.minByOrNull { kotlin.math.abs(it - s.packetLossMax) } ?: 0.05
        relCard.addView(
            UiHelper.segmentedSelector(
                context,
                tr("Max packet loss before keyframe"),
                lossThresholds,
                curLoss,
                labelOf = { "${(it * 100).toInt()}%" }
            ) { v ->
                s = s.copy(packetLossMax = v)
                save()
            }
        )

        val (disAudioRow, _) = UiHelper.switchRow(
            context,
            tr("Disable audio stream"),
            null,
            s.disableAudio
        ) { c -> s = s.copy(disableAudio = c); save() }
        relCard.addView(disAudioRow)

        val (disVideoRow, _) = UiHelper.switchRow(
            context,
            tr("Disable video stream (Controller / Audio only)"),
            null,
            s.disableVideo
        ) { c -> s = s.copy(disableVideo = c); save() }
        relCard.addView(disVideoRow)

        val (pwrRow, _) = UiHelper.switchRow(
            context,
            tr("Turn console off when leaving"),
            null,
            s.powerOffOnStop
        ) { c -> s = s.copy(powerOffOnStop = c); save() }
        relCard.addView(pwrRow)
        box.addView(relCard)

        UiHelper.showDialog(context, tr("Playback"), box)
    }
}
