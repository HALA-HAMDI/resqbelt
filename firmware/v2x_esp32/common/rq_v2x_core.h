/* ResQBelt V2X receiver core (nearby car). Portable C (C99/C++), only needs mbedTLS (ESP32 Arduino core and PC).
 *
 * Checks every received frame, in this order:
 *   1. length + message type            -> BAD_LEN / BAD_TYPE
 *   2. ECDSA P-256 signature (r||s)      -> BAD_SIG       (signed by the vehicle's key = keys/v2x_pub.pem)
 *   TIME_BEACON (type 2, '<BI' + sig):
 *   3. newer than every beacon before    -> BEACON_OLD    (the "floor" is kept in flash: a reboot cannot be used to replay)
 *      -> the car sets its clock: laptop time = beacon time + (local ms since the beacon)
 *   HAZARD_WARNING (type 1, '<BIIIBiiHHB' + sig):
 *   3. a valid beacon in the last 30 s   -> NO_TIME       (without a trusted clock, freshness cannot be checked)
 *   4. |laptop time - timestamp| <= 2 s  -> STALE
 *   5. seq > last seq of that station    -> REPLAY
 * All times are ms modulo 2^32, compared with signed 32-bit differences (so the wrap every 49.7 days is harmless).
 * Implementation is in this header (static functions): include it from ONE .c/.cpp file.
 */
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "mbedtls/ecp.h"
#include "mbedtls/ecdsa.h"
#include "mbedtls/bignum.h"
#include "mbedtls/md.h"

#define RQ_V2X_HAZ_BODY     27u
#define RQ_V2X_BEACON_BODY  5u
#define RQ_V2X_SIG          64u
#define RQ_V2X_HAZ_LEN      (RQ_V2X_HAZ_BODY + RQ_V2X_SIG)       /* 91 */
#define RQ_V2X_BEACON_LEN   (RQ_V2X_BEACON_BODY + RQ_V2X_SIG)    /* 69 */
#define RQ_V2X_TYPE_HAZARD  1u
#define RQ_V2X_TYPE_BEACON  2u
#define RQ_V2X_MAX_AGE_MS   2000
#define RQ_V2X_TIME_VALID_MS 30000u
#define RQ_V2X_STATIONS     8

typedef enum {
    RQ_V2X_OK_HAZARD = 0, RQ_V2X_OK_BEACON, RQ_V2X_BAD_LEN, RQ_V2X_BAD_TYPE, RQ_V2X_BAD_SIG,
    RQ_V2X_NO_TIME, RQ_V2X_STALE, RQ_V2X_REPLAY, RQ_V2X_BEACON_OLD, RQ_V2X_NRESULTS
} rq_v2x_result_t;

static const char *const RQ_V2X_RESULT_NAME[RQ_V2X_NRESULTS] = {
    "OK_HAZARD", "OK_BEACON", "BAD_LEN", "BAD_TYPE", "BAD_SIG", "NO_TIME", "STALE", "REPLAY", "BEACON_OLD"};

typedef struct {
    uint32_t station_id, seq, timestamp_ms;
    uint8_t event_type, ttl_s;
    int32_t lat_e7, lon_e7;
    uint16_t heading_deg_x10, speed_kmh_x10;
    int32_t age_ms;                         /* laptop time - timestamp, when accepted */
} rq_v2x_hazard_t;

typedef struct {
    mbedtls_ecp_group grp;
    mbedtls_ecp_point Q;
    int key_ok;
    int have_time; uint32_t beacon_t, beacon_local;   /* last accepted beacon: laptop time and local time when received */
    int floor_valid; uint32_t floor;                  /* newest beacon time ever accepted (persisted by the caller) */
    int floor_changed;                                /* set when floor moved: the caller saves it to flash */
    struct { uint32_t id, last_seq; int used; } st[RQ_V2X_STATIONS];
    unsigned next_slot;
} rq_v2x_t;

static inline uint32_t rq_v2x_le32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static inline uint16_t rq_v2x_le16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }

/* Returns 0 if the 65-byte public key (0x04 || X || Y) is a valid P-256 point. */
static inline int rq_v2x_init(rq_v2x_t *v, const uint8_t pub65[65]) {
    memset(v, 0, sizeof *v);
    mbedtls_ecp_group_init(&v->grp); mbedtls_ecp_point_init(&v->Q);
    if (mbedtls_ecp_group_load(&v->grp, MBEDTLS_ECP_DP_SECP256R1) != 0) return -1;
    if (mbedtls_ecp_point_read_binary(&v->grp, &v->Q, pub65, 65) != 0) return -2;
    if (mbedtls_ecp_check_pubkey(&v->grp, &v->Q) != 0) return -3;
    v->key_ok = 1;
    return 0;
}

/* Reboot: forget the clock and the sequence numbers (the key stays; the floor must be set again from flash). */
static inline void rq_v2x_reset(rq_v2x_t *v) {
    v->have_time = 0; v->floor_valid = 0; v->floor_changed = 0; v->next_slot = 0;
    memset(v->st, 0, sizeof v->st);
}

static inline void rq_v2x_set_floor(rq_v2x_t *v, uint32_t floor) { v->floor = floor; v->floor_valid = 1; }

/* Laptop time now (valid only if rq_v2x_time_ok). */
static inline uint32_t rq_v2x_now(const rq_v2x_t *v, uint32_t local_ms) { return v->beacon_t + (local_ms - v->beacon_local); }
static inline int rq_v2x_time_ok(const rq_v2x_t *v, uint32_t local_ms) {
    return v->have_time && (uint32_t)(local_ms - v->beacon_local) <= RQ_V2X_TIME_VALID_MS;
}

static inline int rq_v2x_sig_ok(rq_v2x_t *v, const uint8_t *body, size_t n, const uint8_t *sig) {
    uint8_t h[32];
    mbedtls_mpi r, s;
    int ok = 0;
    if (!v->key_ok) return 0;
    if (mbedtls_md(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), body, n, h) != 0) return 0;
    mbedtls_mpi_init(&r); mbedtls_mpi_init(&s);
    if (mbedtls_mpi_read_binary(&r, sig, 32) == 0 && mbedtls_mpi_read_binary(&s, sig + 32, 32) == 0)
        ok = mbedtls_ecdsa_verify(&v->grp, h, sizeof h, &v->Q, &r, &s) == 0;
    mbedtls_mpi_free(&r); mbedtls_mpi_free(&s);
    return ok;
}

static inline rq_v2x_result_t rq_v2x_handle(rq_v2x_t *v, const uint8_t *m, size_t n, uint32_t local_ms, rq_v2x_hazard_t *out) {
    if (n == 0) return RQ_V2X_BAD_LEN;
    if (m[0] == RQ_V2X_TYPE_BEACON) {
        uint32_t t;
        if (n != RQ_V2X_BEACON_LEN) return RQ_V2X_BAD_LEN;
        if (!rq_v2x_sig_ok(v, m, RQ_V2X_BEACON_BODY, m + RQ_V2X_BEACON_BODY)) return RQ_V2X_BAD_SIG;
        t = rq_v2x_le32(m + 1);
        if (v->floor_valid && (int32_t)(t - v->floor) <= 0) return RQ_V2X_BEACON_OLD;
        v->beacon_t = t; v->beacon_local = local_ms; v->have_time = 1;
        v->floor = t; v->floor_valid = 1; v->floor_changed = 1;
        return RQ_V2X_OK_BEACON;
    }
    if (m[0] != RQ_V2X_TYPE_HAZARD) return RQ_V2X_BAD_TYPE;
    if (n != RQ_V2X_HAZ_LEN) return RQ_V2X_BAD_LEN;
    if (!rq_v2x_sig_ok(v, m, RQ_V2X_HAZ_BODY, m + RQ_V2X_HAZ_BODY)) return RQ_V2X_BAD_SIG;
    {
        rq_v2x_hazard_t h;
        int32_t age;
        int i, slot = -1;
        h.station_id = rq_v2x_le32(m + 1); h.seq = rq_v2x_le32(m + 5); h.timestamp_ms = rq_v2x_le32(m + 9);
        h.event_type = m[13]; h.lat_e7 = (int32_t)rq_v2x_le32(m + 14); h.lon_e7 = (int32_t)rq_v2x_le32(m + 18);
        h.heading_deg_x10 = rq_v2x_le16(m + 22); h.speed_kmh_x10 = rq_v2x_le16(m + 24); h.ttl_s = m[26];
        if (!rq_v2x_time_ok(v, local_ms)) return RQ_V2X_NO_TIME;
        age = (int32_t)(rq_v2x_now(v, local_ms) - h.timestamp_ms);
        if (age > RQ_V2X_MAX_AGE_MS || age < -RQ_V2X_MAX_AGE_MS) return RQ_V2X_STALE;
        for (i = 0; i < RQ_V2X_STATIONS; i++)
            if (v->st[i].used && v->st[i].id == h.station_id) { slot = i; break; }
        if (slot >= 0 && h.seq <= v->st[slot].last_seq) return RQ_V2X_REPLAY;
        if (slot < 0) {                                       /* new station: take a free slot, else the oldest one */
            for (i = 0; i < RQ_V2X_STATIONS; i++) if (!v->st[i].used) { slot = i; break; }
            if (slot < 0) { slot = (int)(v->next_slot++ % RQ_V2X_STATIONS); }
            v->st[slot].used = 1; v->st[slot].id = h.station_id;
        }
        v->st[slot].last_seq = h.seq;
        h.age_ms = age;
        if (out) *out = h;
        return RQ_V2X_OK_HAZARD;
    }
}
