// SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL

#include "video-decoder.h"

#include <jni.h>

#include <media/NdkMediaCodec.h>
#include <media/NdkMediaFormat.h>
#include <android/native_window_jni.h>

#include <string.h>
#include <time.h>

#define INPUT_BUFFER_TIMEOUT_MS 10

static uint64_t monotonic_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000ULL);
}

static uint64_t monotonic_us(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000ULL);
}

static void *android_chiaki_video_decoder_output_thread_func(void *user);

ChiakiErrorCode android_chiaki_video_decoder_init(AndroidChiakiVideoDecoder *decoder, ChiakiLog *log, int32_t target_width, int32_t target_height, ChiakiCodec codec, bool hardware_decoding)
{
	decoder->log = log;
	decoder->codec = NULL;
	decoder->window = NULL;
	decoder->timestamp_cur = 0;
	decoder->target_width = target_width;
	decoder->target_height = target_height;
	decoder->target_codec = codec;
	decoder->hardware_decoding = hardware_decoding;
	decoder->using_software_fallback = false;
	atomic_init(&decoder->shutdown_output, false);
	atomic_init(&decoder->frames_decoded, 0);
	atomic_init(&decoder->frames_window_count, 0);
	atomic_init(&decoder->window_start_ms, monotonic_ms());
	for(size_t i = 0; i < 64; i++)
		atomic_init(&decoder->submit_us[i], 0);
	atomic_init(&decoder->decode_us_ema, 0);
	decoder->last_fps = 0.0;
	return chiaki_mutex_init(&decoder->codec_mutex, false);
}

static void kill_decoder(AndroidChiakiVideoDecoder *decoder)
{
	atomic_store(&decoder->shutdown_output, true);
	ssize_t codec_buf_index = AMediaCodec_dequeueInputBuffer(decoder->codec, 1000);
	if(codec_buf_index >= 0)
	{
		CHIAKI_LOGI(decoder->log, "Video Decoder sending EOS buffer");
		AMediaCodec_queueInputBuffer(decoder->codec, (size_t)codec_buf_index, 0, 0, decoder->timestamp_cur++, AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM);
	}
	else
	{
		CHIAKI_LOGE(decoder->log, "Failed to get input buffer for shutting down Video Decoder!");
	}
	chiaki_mutex_unlock(&decoder->codec_mutex);
	chiaki_thread_join(&decoder->output_thread, NULL);
	chiaki_mutex_lock(&decoder->codec_mutex);
	AMediaCodec_stop(decoder->codec);
	AMediaCodec_delete(decoder->codec);
	decoder->codec = NULL;
	if(decoder->window)
	{
		ANativeWindow_release(decoder->window);
		decoder->window = NULL;
	}
	atomic_store(&decoder->shutdown_output, false);
}

void android_chiaki_video_decoder_fini(AndroidChiakiVideoDecoder *decoder)
{
	chiaki_mutex_lock(&decoder->codec_mutex);
	if(decoder->codec)
		kill_decoder(decoder);
	chiaki_mutex_unlock(&decoder->codec_mutex);
	chiaki_mutex_fini(&decoder->codec_mutex);
}

static AMediaCodec *create_decoder(AndroidChiakiVideoDecoder *decoder, const char *mime)
{
	AMediaCodec *codec = NULL;
	if(!decoder->hardware_decoding)
	{
		const char *sw_name = chiaki_codec_is_h265(decoder->target_codec) ? "c2.android.hevc.decoder" : "c2.android.avc.decoder";
		codec = AMediaCodec_createCodecByName(sw_name);
		if(!codec)
		{
			const char *omx_name = chiaki_codec_is_h265(decoder->target_codec) ? "OMX.google.hevc.decoder" : "OMX.google.h264.decoder";
			codec = AMediaCodec_createCodecByName(omx_name);
		}
		if(codec)
		{
			decoder->using_software_fallback = true;
			return codec;
		}
	}
	decoder->using_software_fallback = false;
	return AMediaCodec_createDecoderByType(mime);
}

void android_chiaki_video_decoder_set_surface(AndroidChiakiVideoDecoder *decoder, JNIEnv *env, jobject surface)
{
	chiaki_mutex_lock(&decoder->codec_mutex);

	if(!surface)
	{
		if(decoder->codec)
		{
			kill_decoder(decoder);
			CHIAKI_LOGI(decoder->log, "Decoder shut down after surface was removed");
		}
		goto beach;
	}

	if(decoder->codec)
	{
#if __ANDROID_API__ >= 23
		CHIAKI_LOGI(decoder->log, "Video decoder already initialized, swapping surface");
		ANativeWindow *new_window = ANativeWindow_fromSurface(env, surface);
		AMediaCodec_setOutputSurface(decoder->codec, new_window);
		if(decoder->window)
			ANativeWindow_release(decoder->window);
		decoder->window = new_window;
#else
		CHIAKI_LOGE(decoder->log, "Video Decoder already initialized");
#endif
		goto beach;
	}

	decoder->window = ANativeWindow_fromSurface(env, surface);

	const char *mime = chiaki_codec_is_h265(decoder->target_codec) ? "video/hevc" : "video/avc";
	CHIAKI_LOGI(decoder->log, "Initializing decoder with mime %s (hdr=%d, hw=%d)", mime, chiaki_codec_is_hdr(decoder->target_codec) ? 1 : 0, decoder->hardware_decoding ? 1 : 0);

	decoder->codec = create_decoder(decoder, mime);
	if(!decoder->codec)
	{
		CHIAKI_LOGE(decoder->log, "Failed to create AMediaCodec for mime type %s", mime);
		goto error_surface;
	}

	AMediaFormat *format = AMediaFormat_new();
	AMediaFormat_setString(format, AMEDIAFORMAT_KEY_MIME, mime);
	AMediaFormat_setInt32(format, AMEDIAFORMAT_KEY_WIDTH, decoder->target_width);
	AMediaFormat_setInt32(format, AMEDIAFORMAT_KEY_HEIGHT, decoder->target_height);
	AMediaFormat_setInt32(format, "low-latency", 1);
	if(chiaki_codec_is_hdr(decoder->target_codec))
	{
		AMediaFormat_setInt32(format, "color-standard", 6);
		AMediaFormat_setInt32(format, "color-transfer", 6);
		AMediaFormat_setInt32(format, "color-range", 2);
	}

	media_status_t r = AMediaCodec_configure(decoder->codec, format, decoder->window, NULL, 0);
	if(r != AMEDIA_OK)
	{
		CHIAKI_LOGE(decoder->log, "AMediaCodec_configure() failed: %d", (int)r);
		AMediaFormat_delete(format);
		goto error_codec;
	}

	r = AMediaCodec_start(decoder->codec);
	AMediaFormat_delete(format);
	if(r != AMEDIA_OK)
	{
		CHIAKI_LOGE(decoder->log, "AMediaCodec_start() failed: %d", (int)r);
		goto error_codec;
	}

	atomic_store(&decoder->shutdown_output, false);
	ChiakiErrorCode err = chiaki_thread_create(&decoder->output_thread, android_chiaki_video_decoder_output_thread_func, decoder);
	if(err != CHIAKI_ERR_SUCCESS)
	{
		CHIAKI_LOGE(decoder->log, "Failed to create output thread for AMediaCodec");
		goto error_codec;
	}

	goto beach;

error_codec:
	AMediaCodec_delete(decoder->codec);
	decoder->codec = NULL;

error_surface:
	if(decoder->window)
	{
		ANativeWindow_release(decoder->window);
		decoder->window = NULL;
	}

beach:
	chiaki_mutex_unlock(&decoder->codec_mutex);
}

bool android_chiaki_video_decoder_video_sample(uint8_t *buf, size_t buf_size, int32_t frames_lost, bool frame_recovered, void *user)
{
	bool r = true;
	AndroidChiakiVideoDecoder *decoder = user;
	chiaki_mutex_lock(&decoder->codec_mutex);

	if(!decoder->codec)
	{
		CHIAKI_LOGE(decoder->log, "Received video data, but decoder is not initialized!");
		goto beach;
	}

	while(buf_size > 0)
	{
		ssize_t codec_buf_index = AMediaCodec_dequeueInputBuffer(decoder->codec, INPUT_BUFFER_TIMEOUT_MS * 1000);
		if(codec_buf_index < 0)
		{
			CHIAKI_LOGE(decoder->log, "Failed to get input buffer");
			r = false;
			goto beach;
		}

		size_t codec_buf_size;
		uint8_t *codec_buf = AMediaCodec_getInputBuffer(decoder->codec, (size_t)codec_buf_index, &codec_buf_size);
		size_t codec_sample_size = buf_size;
		if(codec_sample_size > codec_buf_size)
			codec_sample_size = codec_buf_size;
		memcpy(codec_buf, buf, codec_sample_size);
		uint64_t pts = decoder->timestamp_cur++;
		atomic_store_explicit(&decoder->submit_us[pts & 63U], monotonic_us(), memory_order_relaxed);
		media_status_t qr = AMediaCodec_queueInputBuffer(decoder->codec, (size_t)codec_buf_index, 0, codec_sample_size, pts, 0);
		if(qr != AMEDIA_OK)
			CHIAKI_LOGE(decoder->log, "AMediaCodec_queueInputBuffer() failed: %d", (int)qr);
		buf += codec_sample_size;
		buf_size -= codec_sample_size;
	}

beach:
	chiaki_mutex_unlock(&decoder->codec_mutex);
	return r;
}

static void *android_chiaki_video_decoder_output_thread_func(void *user)
{
	AndroidChiakiVideoDecoder *decoder = user;

	while(!atomic_load(&decoder->shutdown_output))
	{
		AMediaCodecBufferInfo info;
		ssize_t status = AMediaCodec_dequeueOutputBuffer(decoder->codec, &info, 10000);
		if(status >= 0)
		{
			// Catch-up optimization: if newer decoded frames are already ready in MediaCodec's
			// output queue (e.g. burst recovery after network jitter), skip rendering intermediate
			// stale frames and present only the latest frame to avoid fast-forward playback.
			while(info.size != 0 && !(info.flags & AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM) && !atomic_load(&decoder->shutdown_output))
			{
				AMediaCodecBufferInfo next_info;
				ssize_t next_status = AMediaCodec_dequeueOutputBuffer(decoder->codec, &next_info, 0);
				if(next_status >= 0)
				{
					AMediaCodec_releaseOutputBuffer(decoder->codec, (size_t)status, false);
					atomic_fetch_add(&decoder->frames_decoded, 1);
					atomic_fetch_add(&decoder->frames_window_count, 1);
					status = next_status;
					info = next_info;
				}
				else if(next_status == AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED || next_status == AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED)
				{
					continue;
				}
				else
				{
					break;
				}
			}

			bool render = info.size != 0 && !atomic_load(&decoder->shutdown_output);
			AMediaCodec_releaseOutputBuffer(decoder->codec, (size_t)status, render);
			if(render)
			{
				uint64_t sub_us = atomic_load_explicit(&decoder->submit_us[((uint64_t)info.presentationTimeUs) & 63U], memory_order_relaxed);
				uint64_t now_us = monotonic_us();
				if(sub_us > 0 && now_us >= sub_us && (now_us - sub_us) < 250000ULL)
				{
					uint64_t delta = now_us - sub_us;
					uint64_t prev = atomic_load_explicit(&decoder->decode_us_ema, memory_order_relaxed);
					uint64_t next = prev == 0 ? delta : (prev * 7ULL + delta) / 8ULL;
					atomic_store_explicit(&decoder->decode_us_ema, next, memory_order_relaxed);
				}
				atomic_fetch_add(&decoder->frames_decoded, 1);
				atomic_fetch_add(&decoder->frames_window_count, 1);
			}
			if(info.flags & AMEDIACODEC_BUFFER_FLAG_END_OF_STREAM)
			{
				CHIAKI_LOGI(decoder->log, "AMediaCodec for Video Decoder reported EOS");
				break;
			}
		}
		else if(status != AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED && status != AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED && atomic_load(&decoder->shutdown_output))
		{
			break;
		}
	}

	CHIAKI_LOGI(decoder->log, "Video Decoder Output Thread exiting");
	return NULL;
}

void android_chiaki_video_decoder_get_stats(AndroidChiakiVideoDecoder *decoder, double *fps_out, uint64_t *frames_out, bool *is_hardware_out, double *decode_ms_out)
{
	uint64_t now = monotonic_ms();
	uint64_t start = atomic_load(&decoder->window_start_ms);
	uint64_t elapsed = now > start ? now - start : 0;
	if(elapsed >= 500)
	{
		uint64_t count = atomic_exchange(&decoder->frames_window_count, 0);
		atomic_store(&decoder->window_start_ms, now);
		decoder->last_fps = (double)count * 1000.0 / (double)elapsed;
	}
	if(fps_out)
		*fps_out = decoder->last_fps;
	if(frames_out)
		*frames_out = atomic_load(&decoder->frames_decoded);
	if(is_hardware_out)
		*is_hardware_out = !decoder->using_software_fallback;
	if(decode_ms_out)
		*decode_ms_out = (double)atomic_load_explicit(&decoder->decode_us_ema, memory_order_relaxed) / 1000.0;
}
