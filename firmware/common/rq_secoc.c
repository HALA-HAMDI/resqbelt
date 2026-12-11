#include "rq_secoc.h"
#include <string.h>

static void put32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24); }
static uint32_t get32(const uint8_t *p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }

static rq_ctr_slot_t *slot(rq_ctr_slot_t *tab, uint16_t id, int create) {
    for (unsigned i = 0; i < RQ_SECOC_MAX_IDS; i++) {
        if (tab[i].id == id && (tab[i].ctr || !create)) return &tab[i];
    }
    if (!create) return NULL;
    for (unsigned i = 0; i < RQ_SECOC_MAX_IDS; i++) if (tab[i].ctr == 0) { tab[i].id = id; return &tab[i]; }
    return &tab[0];
}

void rq_secoc_init(rq_secoc_t *s, const uint8_t key[16], uint32_t max_age_ms) {
    memset(s, 0, sizeof *s);
    rq_cmac_init(&s->cmac, key);
    s->max_age_ms = max_age_ms;
}

static void mac8(const rq_secoc_t *s, uint16_t id, const uint8_t *payload, size_t len, const uint8_t trailer8[8], uint8_t out[8]) {
    uint8_t idb[2] = {(uint8_t)id, (uint8_t)(id >> 8)}, full[16];
    rq_cmac3(&s->cmac, idb, 2, payload, len, trailer8, 8, full);
    memcpy(out, full, 8);
}

size_t rq_secoc_protect(rq_secoc_t *s, uint16_t can_id, const uint8_t *payload, size_t len, uint32_t now_ms, uint8_t *out) {
    rq_ctr_slot_t *sl = slot(s->tx, can_id, 1);
    uint32_t ctr = sl->ctr + 1u;
    if ((int32_t)(now_ms - ctr) > 0) ctr = now_ms;              /* max(last+1, now) */
    sl->ctr = ctr;
    if (out != payload) memmove(out, payload, len);
    put32(out + len, ctr); put32(out + len + 4, now_ms);
    mac8(s, can_id, out, len, out + len, out + len + 8);
    return len + RQ_SECOC_TRAILER;
}

int rq_secoc_verify(rq_secoc_t *s, uint16_t can_id, const uint8_t *frame, size_t len, uint32_t now_ms, size_t *payload_len) {
    if (len < RQ_SECOC_TRAILER) return RQ_SECOC_BAD_LEN;
    size_t pl = len - RQ_SECOC_TRAILER;
    uint8_t m[8];
    mac8(s, can_id, frame, pl, frame + pl, m);
    uint8_t diff = 0;
    for (int i = 0; i < 8; i++) diff |= (uint8_t)(m[i] ^ frame[pl + 8 + i]);   /* constant-time compare */
    if (diff) return RQ_SECOC_BAD_MAC;
    uint32_t ctr = get32(frame + pl), ts = get32(frame + pl + 4);
    rq_ctr_slot_t *sl = slot(s->rx, can_id, 0);
    if (sl && ctr <= sl->ctr) return RQ_SECOC_REPLAY;
    uint32_t age = now_ms - ts;
    if (age > s->max_age_ms && age < 0x80000000u) return RQ_SECOC_LATE;
    if (!sl) sl = slot(s->rx, can_id, 1);
    sl->id = can_id; sl->ctr = ctr;
    if (payload_len) *payload_len = pl;
    return RQ_SECOC_OK;
}
