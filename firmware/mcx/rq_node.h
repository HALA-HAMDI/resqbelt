/* Common CAN node logic for FRDM #1 and #2: secured send/receive, time sync, heartbeats, IDS counters. */
#ifndef RQ_NODE_H
#define RQ_NODE_H
#include <stdint.h>
#include <stdbool.h>
#include "protocol.h"
#include "rq_secoc.h"

/* No valid TIME_SYNC for this long -> our clock may have drifted (the MCU clock is only ~1 % accurate): accept the next
 * authentic TIME_SYNC by its own time stamp (the MAC and the counter still protect it against forgery and replay).
 * Without this, a clock that drifted > 100 ms ahead would reject every TIME_SYNC as LATE and never recover. */
#define RQ_RESYNC_MS 3000u

typedef struct {
    uint8_t node;                 /* RQ_NODEID_SUP / RQ_NODEID_VGW */
    rq_secoc_t sec;
    uint32_t last_hb_tx, boot_ms;
    uint32_t last_seen[16];       /* last valid heartbeat per node id (local ms), 0 = never */
    uint32_t ids_count, last_ids_ms;
    uint8_t  last_ids_reason;
    uint16_t last_ids_id;
    uint32_t ids_by_reason[8];    /* rejected frames per IdsReason (index = reason code) */
    uint32_t last_sync_ms;        /* local time of the last accepted TIME_SYNC (0 = never) */
    uint32_t resyncs;             /* times the clock was re-synced after a long gap */
    uint16_t own_ids[8];          /* CAN ids this node has sent: only we may send them (anti-spoofing) */
    uint8_t  n_own;
    void (*on_tx)(uint16_t id, const uint8_t *frame, uint8_t len);   /* optional: called for every frame we send */
} rq_node_t;

void rq_node_init(rq_node_t *n, uint8_t node_id, const uint8_t key[16]);
/* Protect + send a secured message. Returns false if time is not synced yet (secured frames need synced time). */
bool rq_node_send(rq_node_t *n, uint16_t id, const void *payload, uint8_t len);
/* Verify a received frame. Returns RQ_SECOC_OK and copies the payload, or a rejection reason (also counted).
 * A frame carrying one of OUR OWN CAN ids comes from an impostor (FlexCAN self-reception is off) -> SPOOFED_ID.
 * Handles TIME_SYNC and HEARTBEAT internally (they are still returned for logging). */
int rq_node_receive(rq_node_t *n, uint16_t id, const uint8_t *frame, uint8_t len, uint8_t *payload, uint8_t *plen);
/* Declare a CAN id that only this node sends (also learned automatically on the first send). */
void rq_node_own(rq_node_t *n, uint16_t id);
/* Call from the main loop: sends the 5 Hz heartbeat. */
void rq_node_tick(rq_node_t *n, uint8_t status);
bool rq_node_alive(const rq_node_t *n, uint8_t node_id);
#endif
