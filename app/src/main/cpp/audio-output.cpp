// SPDX-License-Identifier: LicenseRef-AGPL-3.0-only-OpenSSL

#include "audio-output.h"

#include "circular-buf.hpp"

#include <chiaki/log.h>
#include <chiaki/thread.h>

#include <atomic>
#include <mutex>
#include <oboe/Oboe.h>

#define BUFFER_CHUNK_SIZE 1024
#define BUFFER_CHUNKS_COUNT 16
#define CATCHUP_DRAIN_BYTES 8192

using AudioBuffer = CircularBuffer<BUFFER_CHUNKS_COUNT, BUFFER_CHUNK_SIZE>;

class AudioOutput;

class AudioOutputCallback: public oboe::AudioStreamCallback
{
private:
	AudioOutput *audio_output;

public:
	AudioOutputCallback(AudioOutput *audio_output) : audio_output(audio_output) {}
	oboe::DataCallbackResult onAudioReady(oboe::AudioStream *stream, void *audioData, int32_t numFrames) override;
	void onErrorBeforeClose(oboe::AudioStream *stream, oboe::Result error) override;
	void onErrorAfterClose(oboe::AudioStream *stream, oboe::Result error) override;
};

struct AudioOutput
{
	ChiakiLog *log = nullptr;
	std::mutex stream_mutex;
	oboe::ManagedStream stream;
	AudioOutputCallback stream_callback;
	AudioBuffer buf;
	std::atomic<bool> muted{false};
	std::atomic<bool> stopped{false};
	std::atomic<bool> trim_requested{false};

	AudioOutput() : stream_callback(this) {}
};

extern "C" void *android_chiaki_audio_output_new(ChiakiLog *log)
{
	auto r = new AudioOutput();
	r->log = log;
	return r;
}

extern "C" void android_chiaki_audio_output_stop(void *audio_output)
{
	if(!audio_output)
		return;
	auto ao = reinterpret_cast<AudioOutput *>(audio_output);
	ao->stopped.store(true, std::memory_order_release);
	std::lock_guard<std::mutex> guard(ao->stream_mutex);
	if(ao->stream)
	{
		ao->stream->requestStop();
		ao->stream->close();
		ao->stream = nullptr;
		CHIAKI_LOGI(ao->log, "Audio Output stopped Oboe stream");
	}
}

extern "C" void android_chiaki_audio_output_free(void *audio_output)
{
	if(!audio_output)
		return;
	android_chiaki_audio_output_stop(audio_output);
	auto ao = reinterpret_cast<AudioOutput *>(audio_output);
	delete ao;
}

extern "C" void android_chiaki_audio_output_set_muted(void *audio_output, bool muted)
{
	if(!audio_output)
		return;
	auto ao = reinterpret_cast<AudioOutput *>(audio_output);
	ao->muted.store(muted, std::memory_order_relaxed);
}

extern "C" void android_chiaki_audio_output_settings(uint32_t channels, uint32_t rate, void *audio_output)
{
	if(!audio_output)
		return;
	auto ao = reinterpret_cast<AudioOutput *>(audio_output);
	std::lock_guard<std::mutex> guard(ao->stream_mutex);
	if(ao->stopped.load(std::memory_order_acquire))
		return;

	oboe::AudioStreamBuilder builder;
	builder.setPerformanceMode(oboe::PerformanceMode::LowLatency)
		->setSharingMode(oboe::SharingMode::Exclusive)
		->setFormat(oboe::AudioFormat::I16)
		->setChannelCount(channels)
		->setSampleRate(rate)
		->setCallback(&ao->stream_callback);

	auto result = builder.openManagedStream(ao->stream);
	if(result == oboe::Result::OK)
		CHIAKI_LOGI(ao->log, "Audio Output opened Oboe stream");
	else
		CHIAKI_LOGE(ao->log, "Audio Output failed to open Oboe stream: %s", oboe::convertToText(result));

	if(ao->stream)
	{
		if(ao->stopped.load(std::memory_order_acquire))
		{
			ao->stream->close();
			ao->stream = nullptr;
			return;
		}
		result = ao->stream->start();
		if(result == oboe::Result::OK)
			CHIAKI_LOGI(ao->log, "Audio Output started Oboe stream");
		else
			CHIAKI_LOGE(ao->log, "Audio Output failed to start Oboe stream: %s", oboe::convertToText(result));
	}
}

extern "C" void android_chiaki_audio_output_frame(int16_t *buf, size_t samples_count, void *audio_output)
{
	if(!audio_output)
		return;
	auto ao = reinterpret_cast<AudioOutput *>(audio_output);
	if(ao->stopped.load(std::memory_order_acquire))
		return;

	size_t buf_size = samples_count * sizeof(int16_t);
	size_t pushed = ao->buf.Push(reinterpret_cast<uint8_t *>(buf), buf_size);
	if(pushed < buf_size)
	{
		ao->trim_requested.store(true, std::memory_order_release);
		CHIAKI_LOGW(ao->log, "Audio Output Buffer Overflow; trimming stale backlog");
	}
}

oboe::DataCallbackResult AudioOutputCallback::onAudioReady(oboe::AudioStream *stream, void *audio_data, int32_t num_frames)
{
	if(audio_output->stopped.load(std::memory_order_acquire))
	{
		memset(audio_data, 0, static_cast<size_t>(stream->getBytesPerFrame() * num_frames));
		return oboe::DataCallbackResult::Stop;
	}
	if(stream->getFormat() != oboe::AudioFormat::I16)
	{
		CHIAKI_LOGE(audio_output->log, "Oboe stream has invalid format in callback");
		return oboe::DataCallbackResult::Stop;
	}

	int32_t bytes_per_frame = stream->getBytesPerFrame();
	size_t buf_size_requested = static_cast<size_t>(bytes_per_frame * num_frames);
	auto buf = reinterpret_cast<uint8_t *>(audio_data);

	if(audio_output->trim_requested.exchange(false, std::memory_order_acquire))
	{
		uint8_t discard[BUFFER_CHUNK_SIZE];
		size_t drained = 0;
		while(drained < CATCHUP_DRAIN_BYTES)
		{
			size_t n = audio_output->buf.Pop(discard, sizeof(discard));
			if(n == 0)
				break;
			drained += n;
		}
	}

	size_t buf_size_delivered = audio_output->buf.Pop(buf, buf_size_requested);
	if(audio_output->muted.load(std::memory_order_relaxed))
	{
		memset(buf, 0, buf_size_requested);
		return oboe::DataCallbackResult::Continue;
	}

	if(buf_size_delivered < buf_size_requested)
	{
		CHIAKI_LOGV(audio_output->log, "Audio Output Buffer Underflow!");
		memset(buf + buf_size_delivered, 0, buf_size_requested - buf_size_delivered);
	}

	return oboe::DataCallbackResult::Continue;
}

void AudioOutputCallback::onErrorBeforeClose(oboe::AudioStream *stream, oboe::Result error)
{
	CHIAKI_LOGE(audio_output->log, "Oboe reported error before close: %s", oboe::convertToText(error));
}

void AudioOutputCallback::onErrorAfterClose(oboe::AudioStream *stream, oboe::Result error)
{
	CHIAKI_LOGE(audio_output->log, "Oboe reported error after close: %s", oboe::convertToText(error));
}
