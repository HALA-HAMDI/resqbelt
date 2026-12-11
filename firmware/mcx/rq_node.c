#include "rq_node.h"
#include <string.h>
#include "rq_mcx.h"

void rq_node_init(rq_node_t *n, uint8_t node_id, const uint8_t key[16]) {
    memset(n, 0, sizeof *n);
    n->node = node_id;
    rq_secoc_init(&n->sec, key, RQ_SECOC_MAX_AGE_MS);
    n->boot_ms = rq_ms();
    rq_node_own(n, (uint16_t)(RQ_CAN_ID_HEARTBEAT + node_id));
}

void rq_node_own(rq_node_t *n, uint16_t id) {
    for (uint8_t k = 0; k < n->n_own; k++) if (n->own_ids[k] == id) return;
    if (n->n_own < 8u) n->own_ids[n->n_own++] = id;
}

bool rq_node_send(rq_node_t *n, uint16_t id, const void *payload, uint8_t len) {
    uint8_t buf[64];
    if (!rq_time_synced() || len + RQ_SECOC_TRAILER > sizeof buf) return false;
    size_t total = rq_secoc_protect(&n->sec, id, (const uint8_t *)payload, len, rq_now(), buf);
    rq_node_own(n, id);                                          /* remember: this id is ours */
    if (n->on_tx) n->on_tx(id, buf, (uint8_t)total);
    return rq_can_send(id, buf, (uint8_t)total);
}

int rq_node_receive(rq_node_t *n, uint16_t id, const uint8_t *frame, uint8_t len, uint8_t *payload, uint8_t *plen) {
    uint8_t expect = rq_msg_len(id);
    int r;
    size_t pl = 0;
    bool own = false;
    for (uint8_t k = 0; k < n->n_own; k++) own |= (n->own_ids[k] == id);
    if (own) r = RQ_IDSREASON_SPOOFED_ID;            /* checked first: even a valid MAC cannot make it ours */
    else if (expect == 0 || len < expect) r = (expect == 0) ? 4 /* UNKNOWN_ID */ : RQ_SECOC_BAD_LEN;
    else if (id == RQ_CAN_ID_DIAG) { memcpy(payload, frame, expect); *plen = expect; return RQ_SECOC_OK; }
    else {
        /* Before the first TIME_SYNC our clock is meaningless: for TIME_SYNC only, judge age against its own stamp. */
        uint32_t now = rq_now();
        bool resync = !rq_time_synced() || (n->last_sync_ms && (int32_t)(rq_ms() - n->last_sync_ms) > (int32_t)RQ_RESYNC_MS);
        if (id == RQ_CAN_ID_TIME_SYNC && resync) now = (uint32_t)frame[expect - 12] | ((uint32_t)frame[expect - 11] << 8) |
                                                             ((uint32_t)frame[expect - 10] << 16) | ((uint32_t)frame[expect - 9] << 24);
        else if (!rq_time_synced()) return RQ_SECOC_LATE;   /* cannot judge freshness yet: ignore silently */
        r = rq_secoc_verify(&n->sec, id, frame, expect, now, &pl);
    }
    if (r != RQ_SECOC_OK) {
        n->ids_count++; n->last_ids_ms = rq_ms(); n->last_ids_reason = (uint8_t)r; n->last_ids_id = id;
        n->ids_by_reason[(unsigned)r & 7u]++;
        return r;
    }
    memcpy(payload, frame, pl); *plen = (uint8_t)pl;
    if (id == RQ_CAN_ID_TIME_SYNC) {
        rq_time_sync_t t; memcpy(&t, payload, sizeof t);
        if (n->last_sync_ms && (int32_t)(rq_ms() - n->last_sync_ms) > (int32_t)RQ_RESYNC_MS) n->resyncs++;
        rq_time_set(t.master_time_ms + 1u);                  /* +1 ms: typical USB + CAN latency */
        n->last_sync_ms = rq_stamp();
    } else if (id >= RQ_CAN_ID_HEARTBEAT && id < RQ_CAN_ID_HEARTBEAT + 16u) {
        n->last_seen[id - RQ_CAN_ID_HEARTBEAT] = rq_stamp();
    }
    return RQ_SECOC_OK;
}

void rq_node_tick(rq_node_t *n, uint8_t status) {
    if (rq_ms() - n->last_hb_tx < RQ_HEARTBEAT_PERIOD_MS) return;
    n->last_hb_tx = rq_ms();
    rq_heartbeat_t hb = {.node = n->node, .uptime_ms = rq_ms() - n->boot_ms, .status = status};
    rq_node_send(n, (uint16_t)(RQ_CAN_ID_HEARTBEAT + n->node), &hb, sizeof hb);
}

bool rq_node_alive(const rq_node_t *n, uint8_t node_id) {
    uint32_t t = n->last_seen[node_id & 15u];
    int32_t age = (int32_t)(rq_ms() - t);                 /* signed: a stamp taken "now" can never look 4 billion ms old */
    return t != 0u && age < (int32_t)RQ_HEARTBEAT_LOST_MS;
}
