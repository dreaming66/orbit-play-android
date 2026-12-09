// SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL

#ifndef CHIAKI_JNI_VIDEO_DECODER_H
#define CHIAKI_JNI_VIDEO_DECODER_H

#include <jni.h>
#include <stdatomic.h>

#include <chiaki/thread.h>
#include <chiaki/log.h>
#include <chiaki/common.h>

typedef struct AMediaCodec AMediaCodec;
typedef struct ANativeWindow ANativeWindow;

typedef struct android_chiaki_video_decoder_t
{
	ChiakiLog *log;
	ChiakiMutex codec_mutex;
	AMediaCodec *codec;
	ANativeWindow *window;
	uint64_t timestamp_cur;
	ChiakiThread output_thread;
	atomic_bool shutdown_output;
	int32_t target_width;
	int32_t target_height;
	ChiakiCodec target_codec;
	bool hardware_decoding;
	bool using_software_fallback;
	atomic_uint_fast64_t frames_decoded;
	atomic_uint_fast64_t frames_window_count;
	atomic_uint_fast64_t window_start_ms;
	atomic_uint_fast64_t submit_us[64];
	atomic_uint_fast64_t decode_us_ema;
	double last_fps;
} AndroidChiakiVideoDecoder;

ChiakiErrorCode android_chiaki_video_decoder_init(AndroidChiakiVideoDecoder *decoder, ChiakiLog *log, int32_t target_width, int32_t target_height, ChiakiCodec codec, bool hardware_decoding);
void android_chiaki_video_decoder_fini(AndroidChiakiVideoDecoder *decoder);
void android_chiaki_video_decoder_set_surface(AndroidChiakiVideoDecoder *decoder, JNIEnv *env, jobject surface);
bool android_chiaki_video_decoder_video_sample(uint8_t *buf, size_t buf_size, int32_t frames_lost, bool frame_recovered, void *user);
void android_chiaki_video_decoder_get_stats(AndroidChiakiVideoDecoder *decoder, double *fps_out, uint64_t *frames_out, bool *is_hardware_out, double *decode_ms_out);

#endif
