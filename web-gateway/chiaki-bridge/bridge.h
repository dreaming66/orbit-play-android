#ifndef ORBIT_WEB_GATEWAY_BRIDGE_H
#define ORBIT_WEB_GATEWAY_BRIDGE_H

#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct orbit_bridge_session orbit_bridge_session_t;

typedef struct orbit_bridge_pair_result {
    int ok;
    char regist_key_b64[64];
    char morning_b64[64];
    char nickname[64];
    char error[256];
} orbit_bridge_pair_result_t;

typedef struct orbit_bridge_controller_packet {
    uint32_t buttons;
    uint8_t l2;
    uint8_t r2;
    int16_t lx;
    int16_t ly;
    int16_t rx;
    int16_t ry;
    int8_t t0_id;
    uint16_t t0_x;
    uint16_t t0_y;
    int8_t t1_id;
    uint16_t t1_x;
    uint16_t t1_y;
    float gx;
    float gy;
    float gz;
    float ax;
    float ay;
    float az;
} orbit_bridge_controller_packet_t;

void orbit_bridge_init_once(void);

int orbit_bridge_wakeup(const char *host, const uint8_t *regist_key, size_t regist_key_len, int ps5);

orbit_bridge_pair_result_t orbit_bridge_pair(
    const char *host,
    const uint8_t *psn_account_id,
    size_t psn_len,
    uint32_t pin,
    int ps5
);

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
);

void orbit_bridge_set_controller(orbit_bridge_session_t *sess, const orbit_bridge_controller_packet_t *pkt);
void orbit_bridge_request_idr(orbit_bridge_session_t *sess);
void orbit_bridge_send_pin(orbit_bridge_session_t *sess, const char *pin);
void orbit_bridge_stop(orbit_bridge_session_t *sess);

/* Go cgo callbacks */
extern void goOnVideoFrame(uint64_t handle, void *data, int size);
extern void goOnAudioHeader(uint64_t handle, int channels, int rate, int frameSize);
extern void goOnAudioFrame(uint64_t handle, void *data, int size);
extern void goOnConnected(uint64_t handle);
extern void goOnQuit(uint64_t handle, int reason, char *msg);
extern void goOnPinRequest(uint64_t handle, int incorrect);
extern void goOnRumble(uint64_t handle, int left16, int right16);
extern void goOnTriggerEffects(uint64_t handle, int typeLeft, void *leftData, int typeRight, void *rightData);
extern void goOnLedColor(uint64_t handle, int r, int g, int b);
extern void goOnPlayerIndex(uint64_t handle, int idx);

#ifdef __cplusplus
}
#endif

#endif
