package dev.orbitplay.android.ui

import android.content.Context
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

        box.addView(UiHelper.sectionLabel(context, tr("Video")))

        val resolutions = listOf(360, 540, 720, 1080)
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Resolution"),
                resolutions,
                resolutions.indexOf(s.resolution).coerceAtLeast(2),
                labelOf = { "${it}p" }
            ) { _, v ->
                s = s.copy(resolution = v)
                save()
            }
        )

        val fpsOptions = listOf(30, 60)
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Frame rate"),
                fpsOptions,
                fpsOptions.indexOf(s.fps).coerceAtLeast(1),
                labelOf = { "$it fps" }
            ) { _, v ->
                s = s.copy(fps = v)
                save()
            }
        )

        val codecs = listOf(StreamCodec.H264, StreamCodec.HEVC, StreamCodec.HEVC_HDR)
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Video codec"),
                codecs,
                codecs.indexOf(s.codec).coerceAtLeast(0),
                labelOf = {
                    when (it) {
                        StreamCodec.H264 -> tr("H.264")
                        StreamCodec.HEVC -> tr("H.265 (HEVC)")
                        StreamCodec.HEVC_HDR -> tr("H.265 HDR 10-bit")
                    }
                }
            ) { _, v ->
                s = s.copy(codec = v)
                save()
            }
        )

        val pictureModes = PictureMode.entries.toList()
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Picture size"),
                pictureModes,
                pictureModes.indexOf(s.pictureMode).coerceAtLeast(0),
                labelOf = {
                    when (it) {
                        PictureMode.FIT -> tr("Fit")
                        PictureMode.FILL -> tr("Fill")
                        PictureMode.STRETCH -> tr("Stretch")
                    }
                }
            ) { _, v ->
                s = s.copy(pictureMode = v)
                save()
            }
        )

        val bitrateMbps = (s.bitrateKbps / 1000).coerceIn(1, 50)
        val bitrateLabel = UiHelper.bodyText(context, "${tr("Bitrate")}: $bitrateMbps Mbps")
        box.addView(bitrateLabel)
        val seek = SeekBar(context).apply {
            max = 49
            progress = bitrateMbps - 1
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, p: Int, fromUser: Boolean) {
                    val mbps = p + 1
                    bitrateLabel.text = "${tr("Bitrate")}: $mbps Mbps"
                    if (fromUser) {
                        s = s.copy(bitrateKbps = mbps * 1000)
                        save()
                    }
                }
                override fun onStartTrackingTouch(sb: SeekBar?) {}
                override fun onStopTrackingTouch(sb: SeekBar?) {}
            })
        }
        box.addView(seek)

        val (hwRow, _) = UiHelper.switchRow(
            context,
            tr("Hardware video decoding"),
            tr("Use MediaCodec hardware acceleration when available"),
            s.hardwareDecoding
        ) { c -> s = s.copy(hardwareDecoding = c); save() }
        box.addView(hwRow)

        box.addView(UiHelper.space(context, 8))
        box.addView(UiHelper.sectionLabel(context, tr("Audio & Touch")))

        val (sndRow, _) = UiHelper.switchRow(
            context,
            tr("Sound"),
            null,
            s.soundEnabled
        ) { c -> s = s.copy(soundEnabled = c); save() }
        box.addView(sndRow)

        val (oscRow, _) = UiHelper.switchRow(
            context,
            tr("On-screen virtual controls"),
            tr("Show touch buttons and sticks when no controller is attached"),
            s.onScreenControls
        ) { c -> s = s.copy(onScreenControls = c); save() }
        box.addView(oscRow)

        val (tpRow, _) = UiHelper.switchRow(
            context,
            tr("Touchpad-only overlay"),
            tr("Map screen area to PS5 touchpad gestures"),
            s.touchpadOnly
        ) { c -> s = s.copy(touchpadOnly = c); save() }
        box.addView(tpRow)

        val (kbRow, _) = UiHelper.switchRow(
            context,
            tr("Console keyboard input"),
            tr("Open text dialog when console opens on-screen keyboard"),
            s.keyboardEnabled
        ) { c -> s = s.copy(keyboardEnabled = c); save() }
        box.addView(kbRow)

        box.addView(UiHelper.space(context, 8))
        box.addView(UiHelper.sectionLabel(context, tr("Session & Reliability")))

        val (recRow, _) = UiHelper.switchRow(
            context,
            tr("Reconnect automatically"),
            null,
            s.reconnectEnabled
        ) { c -> s = s.copy(reconnectEnabled = c); save() }
        box.addView(recRow)

        val (idrRow, _) = UiHelper.switchRow(
            context,
            tr("Request IDR on FEC failure"),
            tr("Chiaki-ng fast keyframe recovery after packet bursts"),
            s.enableIdrOnFecFailure
        ) { c -> s = s.copy(enableIdrOnFecFailure = c); save() }
        box.addView(idrRow)

        val lossThresholds = listOf(0.01, 0.05, 0.10, 0.25)
        val curLossIdx = lossThresholds.indexOfFirst { kotlin.math.abs(it - s.packetLossMax) < 0.01 }.let { if (it >= 0) it else 1 }
        box.addView(
            UiHelper.optionSpinner(
                context,
                tr("Max packet loss before keyframe"),
                lossThresholds,
                curLossIdx,
                labelOf = { "${(it * 100).toInt()}%" }
            ) { _, v ->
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
        box.addView(disAudioRow)

        val (disVideoRow, _) = UiHelper.switchRow(
            context,
            tr("Disable video stream (Controller / Audio only)"),
            null,
            s.disableVideo
        ) { c -> s = s.copy(disableVideo = c); save() }
        box.addView(disVideoRow)

        val (pwrRow, _) = UiHelper.switchRow(
            context,
            tr("Turn console off when leaving"),
            null,
            s.powerOffOnStop
        ) { c -> s = s.copy(powerOffOnStop = c); save() }
        box.addView(pwrRow)

        UiHelper.showDialog(context, tr("Playback"), box)
    }
}
