#include "bridge.h"

#include <chiaki/base64.h>
#include <chiaki/common.h>
#include <chiaki/controller.h>
#include <chiaki/discovery.h>
#include <chiaki/log.h>
#include <chiaki/orientation.h>
#include <chiaki/regist.h>
#include <chiaki/session.h>

#include <arpa/inet.h>
#include <netdb.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>

struct orbit_bridge_session {
    uint64_t handle;
    ChiakiLog log;
    ChiakiSession session;
    ChiakiOrientationTracker orient_tracker;
    ChiakiAccelNewZero accel_zero;
    bool initialized;
    bool stopped;
};

static pthread_once_t g_init_once = PTHREAD_ONCE_INIT;

static void init_lib_impl(void) {
    chiaki_lib_init();
}

void orbit_bridge_init_once(void) {
    pthread_once(&g_init_once, init_lib_impl);
}

static bool video_sample_cb(uint8_t *buf, size_t buf_size, int32_t frames_lost, bool frame_recovered, void *user) {
    (void)frames_lost;
    (void)frame_recovered;
    orbit_bridge_session_t *sess = (orbit_bridge_session_t *)user;
    if (!sess || sess->stopped || !buf || buf_size == 0) {
        return true;
    }
    goOnVideoFrame(sess->handle, (void *)buf, (int)buf_size);
    return true;
}

static void audio_header_cb(ChiakiAudioHeader *header, void *user) {
    orbit_bridge_session_t *sess = (orbit_bridge_session_t *)user;
    if (!sess || sess->stopped || !header) {
        return;
    }
    goOnAudioHeader(sess->handle, (int)header->channels, (int)header->rate, (int)header->frame_size);
}

static void audio_frame_cb(uint8_t *buf, size_t buf_size, void *user) {
    orbit_bridge_session_t *sess = (orbit_bridge_session_t *)user;
    if (!sess || sess->stopped || !buf || buf_size == 0) {
        return;
    }
    goOnAudioFrame(sess->handle, (void *)buf, (int)buf_size);
}

static void event_cb(ChiakiEvent *event, void *user) {
    orbit_bridge_session_t *sess = (orbit_bridge_session_t *)user;
    if (!sess || !event) {
        return;
    }
    switch (event->type) {
    case CHIAKI_EVENT_CONNECTED:
        goOnConnected(sess->handle);
        break;
    case CHIAKI_EVENT_QUIT: {
        const char *str = event->quit.reason_str ? event->quit.reason_str : chiaki_quit_reason_string(event->quit.reason);
        goOnQuit(sess->handle, (int)event->quit.reason, (char *)(str ? str : ""));
        break;
    }
    case CHIAKI_EVENT_LOGIN_PIN_REQUEST:
        goOnPinRequest(sess->handle, event->login_pin_request.pin_incorrect ? 1 : 0);
        break;
    case CHIAKI_EVENT_RUMBLE:
        goOnRumble(sess->handle, (int)event->rumble.left, (int)event->rumble.right);
        break;
    case CHIAKI_EVENT_TRIGGER_EFFECTS:
        goOnTriggerEffects(
            sess->handle,
            (int)event->trigger_effects.type_left,
            event->trigger_effects.left,
            (int)event->trigger_effects.type_right,
            event->trigger_effects.right
        );
        break;
    case CHIAKI_EVENT_LED_COLOR:
        goOnLedColor(sess->handle, (int)event->led_state[0], (int)event->led_state[1], (int)event->led_state[2]);
        break;
    case CHIAKI_EVENT_PLAYER_INDEX:
        goOnPlayerIndex(sess->handle, (int)event->player_index);
        break;
    default:
        break;
    }
}

int orbit_bridge_wakeup(const char *host, const uint8_t *regist_key, size_t regist_key_len, int ps5) {
    orbit_bridge_init_once();
    if (!host || !regist_key || regist_key_len == 0) {
        return -1;
    }

    struct addrinfo hints;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_DGRAM;
    struct addrinfo *res = NULL;
    char port_str[16];
    snprintf(port_str, sizeof(port_str), "%d", ps5 ? CHIAKI_DISCOVERY_PORT_PS5 : CHIAKI_DISCOVERY_PORT_PS4);
    if (getaddrinfo(host, port_str, &hints, &res) != 0 || !res) {
        return -1;
    }

    char hex_buf[CHIAKI_SESSION_AUTH_SIZE + 1];
    memset(hex_buf, 0, sizeof(hex_buf));
    size_t copy_len = regist_key_len < CHIAKI_SESSION_AUTH_SIZE ? regist_key_len : CHIAKI_SESSION_AUTH_SIZE;
    memcpy(hex_buf, regist_key, copy_len);
    uint64_t credential = strtoull(hex_buf, NULL, 16);

    ChiakiLog log;
    chiaki_log_init(&log, CHIAKI_LOG_ERROR | CHIAKI_LOG_WARNING, NULL, NULL);
    ChiakiDiscovery disc;
    int rc = -1;
    if (chiaki_discovery_init(&disc, &log, (sa_family_t)res->ai_family) == CHIAKI_ERR_SUCCESS) {
        ChiakiDiscoveryPacket pkt;
        pkt.cmd = CHIAKI_DISCOVERY_CMD_WAKEUP;
        pkt.protocol_version = ps5 ? CHIAKI_DISCOVERY_PROTOCOL_VERSION_PS5 : CHIAKI_DISCOVERY_PROTOCOL_VERSION_PS4;
        pkt.user_credential = credential;
        if (chiaki_discovery_send(&disc, &pkt, res->ai_addr, res->ai_addrlen) == CHIAKI_ERR_SUCCESS) {
            rc = 0;
        }
        chiaki_discovery_fini(&disc);
    }
    freeaddrinfo(res);
    return rc;
}

typedef struct pair_wait_ctx {
    pthread_mutex_t mu;
    pthread_cond_t cv;
    bool done;
    orbit_bridge_pair_result_t res;
} pair_wait_ctx_t;

static void pair_cb(ChiakiRegistEvent *ev, void *user) {
    pair_wait_ctx_t *ctx = (pair_wait_ctx_t *)user;
    pthread_mutex_lock(&ctx->mu);
    if (ev->type == CHIAKI_REGIST_EVENT_TYPE_FINISHED_SUCCESS && ev->registered_host) {
        ctx->res.ok = 1;
        size_t out_len = sizeof(ctx->res.regist_key_b64);
        chiaki_base64_encode((const uint8_t *)ev->registered_host->rp_regist_key,
                             sizeof(ev->registered_host->rp_regist_key),
                             ctx->res.regist_key_b64,
                             out_len);
        out_len = sizeof(ctx->res.morning_b64);
        chiaki_base64_encode(ev->registered_host->rp_key,
                             sizeof(ev->registered_host->rp_key),
                             ctx->res.morning_b64,
                             out_len);
        snprintf(ctx->res.nickname, sizeof(ctx->res.nickname), "%s", ev->registered_host->server_nickname);
    } else if (ev->type == CHIAKI_REGIST_EVENT_TYPE_FINISHED_CANCELED) {
        snprintf(ctx->res.error, sizeof(ctx->res.error), "Pairing canceled");
    } else {
        snprintf(ctx->res.error, sizeof(ctx->res.error), "Pairing failed; verify PS5 IP, PIN, and Account ID");
    }
    ctx->done = true;
    pthread_cond_signal(&ctx->cv);
    pthread_mutex_unlock(&ctx->mu);
}

orbit_bridge_pair_result_t orbit_bridge_pair(
    const char *host,
    const uint8_t *psn_account_id,
    size_t psn_len,
    uint32_t pin,
    int ps5
) {
    orbit_bridge_init_once();
    pair_wait_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    pthread_mutex_init(&ctx.mu, NULL);
    pthread_cond_init(&ctx.cv, NULL);

    ChiakiLog log;
    chiaki_log_init(&log, CHIAKI_LOG_ERROR | CHIAKI_LOG_WARNING, chiaki_log_cb_print, NULL);

    ChiakiRegistInfo info;
    memset(&info, 0, sizeof(info));
    info.target = ps5 ? CHIAKI_TARGET_PS5_1 : CHIAKI_TARGET_PS4_10;
    info.host = host;
    info.broadcast = false;
    info.pin = pin;
    if (psn_account_id && psn_len >= CHIAKI_PSN_ACCOUNT_ID_SIZE) {
        memcpy(info.psn_account_id, psn_account_id, CHIAKI_PSN_ACCOUNT_ID_SIZE);
    }

    ChiakiRegist regist;
    if (chiaki_regist_start(&regist, &log, &info, pair_cb, &ctx) != CHIAKI_ERR_SUCCESS) {
        snprintf(ctx.res.error, sizeof(ctx.res.error), "Failed to start pairing");
        pthread_mutex_destroy(&ctx.mu);
        pthread_cond_destroy(&ctx.cv);
        return ctx.res;
    }

    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    ts.tv_sec += 15;

    pthread_mutex_lock(&ctx.mu);
    while (!ctx.done) {
        if (pthread_cond_timedwait(&ctx.cv, &ctx.mu, &ts) != 0) {
            snprintf(ctx.res.error, sizeof(ctx.res.error), "Pairing timed out after 15s");
            break;
        }
    }
    pthread_mutex_unlock(&ctx.mu);

    chiaki_regist_fini(&regist);
    pthread_mutex_destroy(&ctx.mu);
    pthread_cond_destroy(&ctx.cv);
    return ctx.res;
}

orbit_bridge_session_t *orbit_bridge_start(
    uint64_t handle,
    const char *host,
    const uint8_t *regist_key,
    size_t regist_key_len,
    const uint8_t *morning,
    size_t morning_len,
    int width,
    int height,
    int fps,
    int bitrate,
    int codec
) {
    orbit_bridge_init_once();
    orbit_bridge_session_t *sess = (orbit_bridge_session_t *)calloc(1, sizeof(orbit_bridge_session_t));
    if (!sess) {
        return NULL;
    }
    sess->handle = handle;
    chiaki_log_init(&sess->log, CHIAKI_LOG_WARNING | CHIAKI_LOG_ERROR, chiaki_log_cb_print, NULL);

    ChiakiConnectInfo info;
    memset(&info, 0, sizeof(info));
    info.ps5 = true;
    info.host = host;
    if (regist_key && regist_key_len > 0) {
        size_t n = regist_key_len < CHIAKI_SESSION_AUTH_SIZE ? regist_key_len : CHIAKI_SESSION_AUTH_SIZE;
        memcpy(info.regist_key, regist_key, n);
    }
    if (morning && morning_len > 0) {
        size_t n = morning_len < sizeof(info.morning) ? morning_len : sizeof(info.morning);
        memcpy(info.morning, morning, n);
    }

    ChiakiVideoResolutionPreset res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_720p;
    if (height >= 1080) {
        res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_1080p;
    } else if (height <= 360) {
        res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_360p;
    } else if (height <= 540) {
        res_preset = CHIAKI_VIDEO_RESOLUTION_PRESET_540p;
    }
    ChiakiVideoFPSPreset fps_preset = fps <= 30 ? CHIAKI_VIDEO_FPS_PRESET_30 : CHIAKI_VIDEO_FPS_PRESET_60;
    chiaki_connect_video_profile_preset(&info.video_profile, res_preset, fps_preset);
    if (width > 0 && height > 0) {
        info.video_profile.width = (unsigned int)width;
        info.video_profile.height = (unsigned int)height;
    }
    if (bitrate > 0) {
        info.video_profile.bitrate = (unsigned int)bitrate;
    }
    info.video_profile.codec = (ChiakiCodec)codec;
    info.video_profile_auto_downgrade = true;
    info.enable_dualsense = true;
    info.enable_keyboard = false;
    info.packet_loss_max = 0.05;
    info.enable_idr_on_fec_failure = true;
    info.av_reorder_timeout_us = 12000;

    if (chiaki_session_init(&sess->session, &info, &sess->log) != CHIAKI_ERR_SUCCESS) {
        free(sess);
        return NULL;
    }

    chiaki_session_set_event_cb(&sess->session, event_cb, sess);
    chiaki_session_set_video_sample_cb(&sess->session, video_sample_cb, sess);

    ChiakiAudioSink sink;
    memset(&sink, 0, sizeof(sink));
    sink.user = sess;
    sink.header_cb = audio_header_cb;
    sink.frame_cb = audio_frame_cb;
    chiaki_session_set_audio_sink(&sess->session, &sink);

    chiaki_orientation_tracker_init(&sess->orient_tracker);
    chiaki_accel_new_zero_set_inactive(&sess->accel_zero, true);

    sess->initialized = true;
    if (chiaki_session_start(&sess->session) != CHIAKI_ERR_SUCCESS) {
        chiaki_session_fini(&sess->session);
        free(sess);
        return NULL;
    }
    return sess;
}

void orbit_bridge_set_controller(orbit_bridge_session_t *sess, const orbit_bridge_controller_packet_t *pkt) {
    if (!sess || sess->stopped || !sess->initialized || !pkt) {
        return;
    }
    ChiakiControllerState st;
    chiaki_controller_state_set_idle(&st);
    st.buttons = pkt->buttons;
    st.l2_state = pkt->l2;
    st.r2_state = pkt->r2;
    st.left_x = pkt->lx;
    st.left_y = pkt->ly;
    st.right_x = pkt->rx;
    st.right_y = pkt->ry;
    st.touches[0].id = pkt->t0_id;
    st.touches[0].x = pkt->t0_x;
    st.touches[0].y = pkt->t0_y;
    st.touches[1].id = pkt->t1_id;
    st.touches[1].x = pkt->t1_x;
    st.touches[1].y = pkt->t1_y;
    st.gyro_x = pkt->gx;
    st.gyro_y = pkt->gy;
    st.gyro_z = pkt->gz;
    st.accel_x = pkt->ax;
    st.accel_y = pkt->ay;
    st.accel_z = pkt->az;
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    uint32_t ts_us = (uint32_t)((uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000ULL));
    chiaki_orientation_tracker_update(&sess->orient_tracker, pkt->gx, pkt->gy, pkt->gz, pkt->ax, pkt->ay, pkt->az, &sess->accel_zero, false, ts_us);
    chiaki_orientation_tracker_apply_to_controller_state(&sess->orient_tracker, &st);
    chiaki_session_set_controller_state(&sess->session, &st);
}

void orbit_bridge_request_idr(orbit_bridge_session_t *sess) {
    if (!sess || sess->stopped || !sess->initialized) {
        return;
    }
    chiaki_session_request_idr(&sess->session);
}

void orbit_bridge_send_pin(orbit_bridge_session_t *sess, const char *pin) {
    if (!sess || sess->stopped || !sess->initialized || !pin) {
        return;
    }
    chiaki_session_set_login_pin(&sess->session, (const uint8_t *)pin, strlen(pin));
}

void orbit_bridge_stop(orbit_bridge_session_t *sess) {
    if (!sess) {
        return;
    }
    sess->stopped = true;
    if (sess->initialized) {
        chiaki_session_stop(&sess->session);
        chiaki_session_join(&sess->session);
        chiaki_session_fini(&sess->session);
        sess->initialized = false;
    }
    free(sess);
}
