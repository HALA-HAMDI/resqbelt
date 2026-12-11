/* SecOC-style CAN-FD authentication. Byte-for-byte compatible with common/secoc.py.
 * Frame: [payload][counter u32 LE][timestamp_ms u32 LE][MAC 8 B]
 * MAC = AES-128-CMAC(key, can_id u16 LE || payload || counter || timestamp)[0..7]
 * Freshness counter = max(last + 1, now_ms)  (time-based, survives reboots). */
#ifndef RQ_SECOC_H
#define RQ_SECOC_H
#include <stdint.h>
#include <stddef.h>
#include "rq_aes_cmac.h"

#define RQ_SECOC_TRAILER 16u
#define RQ_SECOC_MAX_IDS 24u

enum { RQ_SECOC_OK = 0, RQ_SECOC_BAD_MAC = 1, RQ_SECOC_REPLAY = 2, RQ_SECOC_LATE = 3, RQ_SECOC_BAD_LEN = 6 }; /* = IdsReason */

typedef struct { uint16_t id; uint32_t ctr; } rq_ctr_slot_t;

typedef struct {
    rq_cmac_t cmac;
    uint32_t max_age_ms;
    rq_ctr_slot_t tx[RQ_SECOC_MAX_IDS], rx[RQ_SECOC_MAX_IDS];
} rq_secoc_t;

void rq_secoc_init(rq_secoc_t *s, const uint8_t key[16], uint32_t max_age_ms);
/* Writes payload + trailer into out (out may equal payload). Returns total length. */
size_t rq_secoc_protect(rq_secoc_t *s, uint16_t can_id, const uint8_t *payload, size_t len, uint32_t now_ms, uint8_t *out);
/* Returns RQ_SECOC_OK and *payload_len, or a rejection reason. Does not modify state on rejection. */
int rq_secoc_verify(rq_secoc_t *s, uint16_t can_id, const uint8_t *frame, size_t len, uint32_t now_ms, size_t *payload_len);
#endif
