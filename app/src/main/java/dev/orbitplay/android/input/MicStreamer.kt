package dev.orbitplay.android.input

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import androidx.core.content.ContextCompat
import dev.orbitplay.android.lib.Session
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Captures 48kHz PCM microphone audio and pushes stereo 480-sample packets
 * (960 shorts = 10ms frame) to Chiaki's constant-bitrate Opus mic encoder.
 */
class MicStreamer(private val context: Context) {
    companion object {
        private const val TAG = "MicStreamer"
        private const val SAMPLE_RATE = 48000
        private const val FRAME_SAMPLES = 480
    }

    private val running = AtomicBoolean(false)
    private var thread: Thread? = null

    val isRunning: Boolean get() = running.get()

    fun hasRecordPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, android.Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission")
    fun start(session: Session): Boolean {
        if (!hasRecordPermission()) return false
        if (running.getAndSet(true)) return true

        session.connectMicrophone()
        session.toggleMicrophone(false)

        thread = Thread({
            val minBuf = AudioRecord.getMinBufferSize(
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            ).coerceAtLeast(FRAME_SAMPLES * 4)

            val recorder = try {
                AudioRecord(
                    MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    minBuf
                )
            } catch (e: Exception) {
                Log.w(TAG, "AudioRecord creation failed", e)
                running.set(false)
                return@Thread
            }

            if (recorder.state != AudioRecord.STATE_INITIALIZED) {
                recorder.release()
                running.set(false)
                return@Thread
            }

            val mono = ShortArray(FRAME_SAMPLES)
            val stereo = ShortArray(FRAME_SAMPLES * 2)
            try {
                recorder.startRecording()
                while (running.get()) {
                    var offset = 0
                    while (offset < FRAME_SAMPLES && running.get()) {
                        val read = recorder.read(mono, offset, FRAME_SAMPLES - offset)
                        if (read > 0) {
                            offset += read
                        } else {
                            break
                        }
                    }
                    if (!running.get() || offset < FRAME_SAMPLES) continue
                    for (i in 0 until FRAME_SAMPLES) {
                        val s = mono[i]
                        stereo[i * 2] = s
                        stereo[i * 2 + 1] = s
                    }
                    session.sendMicPcm(stereo, stereo.size)
                }
            } catch (e: Exception) {
                Log.w(TAG, "Mic stream error", e)
            } finally {
                try {
                    recorder.stop()
                } catch (_: Exception) {
                }
                recorder.release()
                session.toggleMicrophone(true)
            }
        }, "orbit-mic-streamer").apply {
            isDaemon = true
            start()
        }
        return true
    }

    fun stop(session: Session? = null) {
        running.set(false)
        thread?.join(250)
        thread = null
        session?.toggleMicrophone(true)
    }
}
